"""Validate generated contracts, examples, and malformed-message regressions.

Run: python -m pip install -r tools/requirements-validation.txt
     python tools/validate_specs.py
"""
import contextlib
import copy
from datetime import datetime
import io
import json
from pathlib import Path
import re
import runpy
import sys
import tempfile
import unittest

import jsonschema
import yaml


ROOT = Path(__file__).resolve().parents[1]
FILES = ["specs/asyncapi/roomscanner-kafka.yaml"]
DOCS = {name: yaml.safe_load((ROOT / name).read_text(encoding="utf-8")) for name in FILES}
ASYNC = DOCS[FILES[0]]
MESSAGES = ASYNC["components"]["messages"]


def validator(doc, schema):
    # The generated schemas use JSON Schema Draft 4 features only.
    return jsonschema.Draft4Validator({"components": doc["components"], "allOf": [schema]},
                                     format_checker=jsonschema.FormatChecker())


def example(message, index=0):
    return copy.deepcopy(MESSAGES[message]["examples"][index]["payload"])


def objects(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from objects(value)


class ContractValidation(unittest.TestCase):
    def assert_valid(self, message, data):
        errors = list(validator(ASYNC, MESSAGES[message]["payload"]).iter_errors(data))
        self.assertFalse(errors, "\n".join(error.message for error in errors[:3]))

    def assert_invalid(self, message, data):
        self.assertFalse(validator(ASYNC, MESSAGES[message]["payload"]).is_valid(data),
                         f"Malformed {message} accepted: {data}")

    def test_kafka_is_the_only_partner_transport(self):
        self.assertFalse((ROOT / "specs/openapi").exists(), "The contract defines no partner REST API.")
        self.assertEqual(ASYNC["servers"]["squadBroker"]["protocol"], "kafka-secure")
        self.assertNotIn("TokenRequest", ASYNC["components"]["schemas"])

    def test_every_embedded_example(self):
        count = 0
        for path, doc in DOCS.items():
            examples = ((name + "/" + ex["name"], msg["payload"], ex["payload"])
                        for name, msg in doc["components"]["messages"].items()
                        for ex in msg.get("examples", []))
            for name, schema, data in examples:
                count += 1
                with self.subTest(file=path, example=name):
                    errors = list(validator(doc, schema).iter_errors(data))
                    self.assertFalse(errors, "\n".join(error.message for error in errors[:3]))
        print(f"Validated {count} embedded examples.")

    def test_generator_matches_checked_in_specs(self):
        with tempfile.TemporaryDirectory(prefix="roomscanner-contract-") as output:
            previous = sys.argv[:]
            try:
                sys.argv = ["generate_specs.py", output]
                with contextlib.redirect_stdout(io.StringIO()):
                    runpy.run_path(str(ROOT / "tools/generate_specs.py"), run_name="__main__")
            finally:
                sys.argv = previous
            for path in FILES:
                with self.subTest(file=path):
                    generated = yaml.safe_load((Path(output) / path).read_text(encoding="utf-8"))
                    self.assertEqual(generated, DOCS[path], "Regenerate specs after changing the generator.")

    def test_request_type_cannot_use_another_operations_payload(self):
        data = example("BookingRequest")
        data["payload"] = {"bookingId": data["payload"]["quoteId"],
                           "customerId": data["payload"]["customer"]["customerId"]}
        self.assert_invalid("BookingRequest", data)

    def test_requests_require_transport_metadata_and_write_identity(self):
        for field in ["replyTo", "attempt", "deadline", "traceId", "idempotencyKey"]:
            with self.subTest(missing=field):
                data = example("BookingRequest")
                del data[field]
                self.assert_invalid("BookingRequest", data)
        for field, value in [("replyTo", "rs.search.response.v1"), ("attempt", 0),
                             ("source", "PP"), ("status", "OK")]:
            with self.subTest(field=field):
                data = example("BookingRequest")
                data[field] = value
                self.assert_invalid("BookingRequest", data)

    def test_response_status_and_metadata_match_payload(self):
        data = example("BookingResponse", 1)  # Known business error.
        data["status"] = "OK"
        self.assert_invalid("BookingResponse", data)
        data = example("BookingResponse")
        data["status"] = "ERROR"
        self.assert_invalid("BookingResponse", data)
        for field in ["status", "causationId", "traceId"]:
            data = example("BookingResponse")
            del data[field]
            self.assert_invalid("BookingResponse", data)
        for field, value in [("replyTo", "rs.booking.request.v1"), ("attempt", 1),
                             ("deadline", "2026-12-01T03:00:45Z"), ("source", "CP")]:
            data = example("BookingResponse")
            data[field] = value
            self.assert_invalid("BookingResponse", data)
        data = example("BookingResponse", 1)
        del data["payload"]["error"]["httpStatus"]
        self.assert_invalid("BookingResponse", data)

    def test_payment_mode_requires_matching_gateway_state_and_references(self):
        for field in ["paymentReference", "chargeReference", "paidAt"]:
            data = example("BookingRequest")
            del data["payload"]["payment"][field]
            self.assert_invalid("BookingRequest", data)
        for field, value in [("gateway", "NONE"), ("state", "SIMULATED_ISSUED"),
                             ("gateway", "PAYPAL_SANDBOX"), ("mode", "DIRECT"), ("state", "CAPTURED"),
                             ("paymentReference", ""), ("chargeReference", "")]:
            data = example("BookingRequest")
            data["payload"]["payment"][field] = value
            self.assert_invalid("BookingRequest", data)
        for mode, gateway, state, references in [
            ("SIMULATED", "NONE", "SIMULATED_ISSUED", {}),
            ("DIRECT", "PAYPAL_SANDBOX", "CAPTURED",
             {"paymentReference": "PAYPAL-CAPTURE-TEST", "paidAt": "2026-12-01T03:00:00Z"}),
        ]:
            data = example("BookingRequest")
            previous = data["payload"]["payment"]
            data["payload"]["payment"] = {"mode": mode, "gateway": gateway, "state": state,
                                           "orderId": previous["orderId"], "amount": previous["amount"], **references}
            self.assert_invalid("BookingRequest", data)

    def test_only_stripe_escrow_quotes_and_booking_statuses(self):
        schemas = ASYNC["components"]["schemas"]
        request = validator(ASYNC, schemas["QuoteRequest"])
        quote = validator(ASYNC, schemas["Quote"])
        status = validator(ASYNC, schemas["BookingPaymentStatus"])
        req = next(ex["payload"]["payload"] for ex in MESSAGES["BookingRequest"]["examples"]
                   if ex["name"] == "createQuote")
        reply = next(ex["payload"]["payload"] for ex in MESSAGES["BookingResponse"]["examples"]
                     if ex["name"] == "createQuoteResult")
        payment = example("BookingResponse")["payload"]["payment"]
        self.assertTrue(request.is_valid(req))
        self.assertTrue(quote.is_valid(reply))
        self.assertTrue(status.is_valid(payment))
        for mode, gateway in [("DIRECT", "PAYPAL_SANDBOX"), ("SIMULATED", "NONE")]:
            self.assertFalse(request.is_valid(dict(req, paymentMode=mode)))
            self.assertFalse(quote.is_valid(dict(reply, payee=dict(reply["payee"], gateway=gateway))))
            self.assertFalse(status.is_valid(dict(payment, mode=mode)))
        self.assertFalse(quote.is_valid({k: v for k, v in reply.items() if k != "payee"}))
        self.assertFalse(quote.is_valid(dict(reply, payee=dict(reply["payee"], payeeAccountId=""))))
        for field in ("originalPaymentReference", "escrowStatus"):
            self.assertFalse(status.is_valid({k: v for k, v in payment.items() if k != field}))

    def test_favorite_event_fields_and_discriminators(self):
        for field in ["customerId", "favoriteId", "favoritedAt"]:
            data = example("EventFavoriteChanged")
            del data["payload"][field]
            self.assert_invalid("EventFavoriteChanged", data)
        data = example("EventFavoriteChanged")
        data["type"] = "FAVORITE_REMOVED"
        self.assert_invalid("EventFavoriteChanged", data)
        data = example("EventFavoriteChanged")
        data["status"] = "OK"
        self.assert_invalid("EventFavoriteChanged", data)
        deleted = next(ex["payload"] for ex in MESSAGES["EventFavoriteChanged"]["examples"]
                       if ex["payload"]["type"] == "EVENT_DELETED")
        self.assert_valid("EventFavoriteChanged", copy.deepcopy(deleted))
        data = copy.deepcopy(deleted)
        data["payload"]["customerId"] = "7d1e2f30-0000-4000-8000-000000000902"
        self.assert_invalid("EventFavoriteChanged", data)
        data = copy.deepcopy(deleted)
        data["payload"]["changeType"] = "EVENT_DATES_CHANGED"
        self.assert_invalid("EventFavoriteChanged", data)

    def test_rejected_booking_only_authorizes_payer_refund(self):
        check = validator(ASYNC, ASYNC["components"]["schemas"]["Error"])
        base = example("BookingResponse", 1)["payload"]["error"]
        self.assertTrue(base["refundRequiredByPayer"])
        self.assertTrue(check.is_valid({"error": base}))
        for status in ("PENDING", "SUCCEEDED", "FAILED"):
            old = dict(base, refundRequiredByPayer=False, refundIssuedByBeneficiary=True,
                       returnPaymentReference="re_test", returnPaymentStatus=status)
            self.assertFalse(check.is_valid({"error": old}))
        for field in ({"refundIssuedByBeneficiary": True}, {"returnPaymentReference": "re_test"},
                      {"returnPaymentStatus": "SUCCEEDED"}):
            self.assertFalse(check.is_valid({"error": dict(base, **field)}))

    def test_refund_flags_are_not_allowed_on_conflicts_or_uncertain_outcomes(self):
        check = validator(ASYNC, ASYNC["components"]["schemas"]["Error"])
        error = {"message": "m", "requestId": "r", "timestamp": "2026-12-01T03:00:01Z"}
        for code in ("ORDER_ALREADY_BOUND", "QUOTE_ALREADY_CONSUMED", "PAYMENT_ALREADY_BOUND", "IDEMPOTENCY_CONFLICT",
                     "PAYMENT_REFERENCE_MISMATCH", "PAYMENT_NOT_CAPTURED", "SERVICE_UNAVAILABLE"):
            with self.subTest(code=code):
                self.assertTrue(check.is_valid({"error": dict(error, code=code, refundRequiredByPayer=False)}))
                self.assertFalse(check.is_valid({"error": dict(error, code=code, refundRequiredByPayer=True)}))
                self.assertFalse(check.is_valid({"error": dict(error, code=code, refundRequiredByPayer=False,
                                                               refundIssuedByBeneficiary=True, returnPaymentReference="re_test",
                                                               returnPaymentStatus="PENDING")}))
        kafka_error = example("BookingResponse", 1)
        self.assert_valid("BookingResponse", kafka_error)
        kafka_error["payload"]["error"]["httpStatus"] = 503
        self.assert_invalid("BookingResponse", kafka_error)

    def test_reversal_outcome_requires_reference_or_failure_cause(self):
        schema = ASYNC["components"]["schemas"]["BookingPaymentStatus"]
        sample = copy.deepcopy(example("BookingResponse")["payload"]["payment"])
        sample["transferReversalStatus"] = "SUCCEEDED"
        check = validator(ASYNC, schema)
        self.assertFalse(check.is_valid(sample))
        sample["transferReversalReference"] = "trr_contract_test"
        self.assertTrue(check.is_valid(sample))
        sample["transferReversalStatus"] = "FAILED"
        self.assertFalse(check.is_valid(sample))
        sample["transferReversalFailureCause"] = "insufficient_balance"
        self.assertTrue(check.is_valid(sample))

    def test_deadline_budgets_and_response_correlation_examples(self):
        requests = {}
        for message in MESSAGES.values():
            for ex in message.get("examples", []):
                data = ex["payload"]
                if "replyTo" not in data:
                    continue
                start = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(data["deadline"].replace("Z", "+00:00"))
                expected = (45 if data["type"] in {"CREATE_QUOTE", "CREATE_BOOKING", "CANCEL_BOOKING"}
                            else 20 if data["type"] == "GET_RATING_STATISTICS" else 12)
                self.assertEqual((end - start).total_seconds(), expected)
                requests[data["messageId"]] = data
        for message in MESSAGES.values():
            for ex in message.get("examples", []):
                response = ex["payload"]
                if "status" not in response:
                    continue
                request = requests[response["causationId"]]
                self.assertEqual(response["type"], request["type"] + "_RESULT")
                self.assertEqual(response["correlationId"], request["correlationId"])
                self.assertEqual(response["traceId"], request["traceId"])
                if response["status"] == "ERROR":
                    self.assertEqual(response["payload"]["error"]["requestId"], request["messageId"])
                if request["type"] == "CREATE_BOOKING":
                    self.assertLessEqual(request["payload"]["payment"]["paidAt"], request["timestamp"])

    def test_order_reconciliation_binding_is_available(self):
        payload = ASYNC["components"]["schemas"]["ListBookingsRequest"]
        self.assertIn("orderId", payload["properties"])

    def test_wire_identifiers_timestamps_and_phone_syntax(self):
        for field, value in [("messageId", "e1a2b3c4-0000-1000-8000-00000000a001"),
                             ("messageId", "E1A2B3C4-0000-4000-8000-00000000A001"),
                             ("timestamp", "2026-12-01T10:00:00+07:00"),
                             ("timestamp", "2026-12-01T03:00:00.12Z")]:
            data = example("BookingRequest")
            data[field] = value
            self.assert_invalid("BookingRequest", data)
        data = example("BookingRequest")
        data["payload"]["customer"]["phone"] = "+1234567890123456"
        self.assert_invalid("BookingRequest", data)

    def test_membership_and_discount_contract_rules(self):
        for membership in [{"tier": "PREMIUM", "status": "ACTIVE"},
                           {"tier": "STANDARD", "status": "ACTIVE"}]:
            data = example("BookingRequest")
            data["payload"]["membership"] = membership
            self.assert_invalid("BookingRequest", data)
        data = example("BookingRequest")
        data["payload"]["membership"] = {"tier": "STANDARD", "status": "NONE"}
        self.assert_valid("BookingRequest", data)
        data = example("BookingResponse")
        data["payload"]["priceBreakdown"]["discount"]["value"] = 101
        self.assert_invalid("BookingResponse", data)

    def test_stay_queries_require_both_dates(self):
        for ex in MESSAGES["SearchRequest"]["examples"]:
            data = copy.deepcopy(ex["payload"])
            data["payload"]["checkInDate"] = "2027-04-10"
            data["payload"].pop("checkOutDate", None)
            self.assert_invalid("SearchRequest", data)

    def test_cancellation_and_event_outcomes(self):
        data = next(copy.deepcopy(ex["payload"]) for ex in MESSAGES["BookingStatusEvent"]["examples"]
                    if ex["payload"]["type"] == "BOOKING_CANCELLED")
        del data["payload"]["booking"]["cancellation"]
        self.assert_invalid("BookingStatusEvent", data)
        data = example("BookingStatusEvent")
        del data["payload"]["emailData"]
        self.assert_invalid("BookingStatusEvent", data)
        data = example("BookingStatusEvent")
        data["payload"]["booking"]["status"] = "PENDING_APPROVAL"
        self.assert_invalid("BookingStatusEvent", data)
        data = example("BookingResponse")
        data["payload"]["payment"]["returnPaymentStatus"] = "SUCCEEDED"
        self.assert_invalid("BookingResponse", data)
        data = example("BookingResponse")
        data["payload"]["payment"]["escrowStatus"] = "RELEASED"
        self.assert_invalid("BookingResponse", data)

    def test_escrow_examples_keep_approval_and_release_separate(self):
        events = {ex["name"]: ex["payload"]["payload"] for ex in MESSAGES["BookingStatusEvent"]["examples"]}
        approval = events["confirmed"]
        approved_payment = approval["booking"]["payment"]
        self.assertEqual(approved_payment["escrowStatus"], "RELEASED")
        self.assertEqual(approved_payment["releaseReference"], events["escrowReleased"]["booking"]["payment"]["releaseReference"])
        for name, status in [("escrowReleased", "RELEASED"), ("escrowReleaseFailedAlternative", "RELEASE_FAILED")]:
            with self.subTest(example=name):
                update = events[name]
                payment = update["booking"]["payment"]
                self.assertEqual(update["eventType"], "ESCROW_RELEASE_UPDATED")
                self.assertEqual(update["sequence"], approval["sequence"] + 1)
                self.assertEqual(update["booking"]["bookingId"], approval["booking"]["bookingId"])
                self.assertEqual(update["booking"]["status"], "CONFIRMED")
                self.assertEqual(payment["orderId"], approved_payment["orderId"])
                self.assertEqual(payment["escrowStatus"], status)
                self.assertEqual(payment["returnPaymentStatus"], "NOT_REQUIRED")
                self.assertEqual("releaseReference" in payment, status == "RELEASED")
                self.assertNotIn("emailData", update)

    def test_booking_event_rejects_wrong_escrow_states(self):
        events = {ex["name"]: ex["payload"] for ex in MESSAGES["BookingStatusEvent"]["examples"]}
        approval = copy.deepcopy(events["confirmed"])
        payment = approval["payload"]["booking"]["payment"]
        del payment["releaseReference"]
        for status in ("RELEASE_PENDING", "RELEASE_FAILED"):
            with self.subTest(status=status):
                payment["escrowStatus"] = status
                self.assert_valid("BookingStatusEvent", approval)
        payment["escrowStatus"] = "HELD"
        self.assert_invalid("BookingStatusEvent", approval)

        update = copy.deepcopy(events["escrowReleased"])
        update["payload"]["booking"]["payment"] = {
            "mode": "DIRECT", "originalPaymentReference": "PAYPAL-CAPTURE-7XK12345AB",
            "returnPaymentStatus": "NOT_REQUIRED",
        }
        self.assert_invalid("BookingStatusEvent", update)

    def test_eligible_review_has_provider_and_stay_evidence(self):
        data = next(copy.deepcopy(ex["payload"]) for ex in MESSAGES["BookingResponse"]["examples"]
                    if ex["payload"]["type"] == "GET_ELIGIBILITY_RESULT")
        data["payload"]["eligible"] = True
        data["payload"].pop("reason", None)
        self.assert_valid("BookingResponse", data)
        del data["payload"]["providerId"]
        self.assert_invalid("BookingResponse", data)

    def test_search_replies_do_not_return_cp_owned_ratings(self):
        # Lecturer clarification of PP-SEARCH-S02: CP owns ratings and comments, so PP does not return them to CP.
        schemas = ASYNC["components"]["schemas"]
        self.assertNotIn("ratingSummary", schemas["ProviderSearchResult"]["properties"])
        self.assertNotIn("latestComments", schemas["BranchDetails"]["properties"])
        self.assertNotIn("RatingSummary", schemas)

    def test_markdown_json_and_complete_kafka_examples(self):
        count = 0
        for directory in ["common", "provider-portal", "customer-portal", "pms"]:
            for path in (ROOT / directory).glob("*.md"):
                content = path.read_text(encoding="utf-8")
                for block in re.finditer(r"```json\s*\n(.*?)\n```", content, re.S):
                    with self.subTest(file=path.name, line=content[:block.start()].count("\n") + 1):
                        data = json.loads(block[1])
                        if not isinstance(data, dict) or not {"type", "schemaVersion", "payload"} <= data.keys():
                            continue
                        # Explicitly abridged explanatory snippets are not wire examples.
                        context = content[max(0, block.start() - 300):block.end() + 300]
                        if "abridged" in context or '"..."' in block[1]:
                            continue
                        count += 1
                        self.assertTrue(any(validator(ASYNC, msg["payload"]).is_valid(data)
                                            for msg in MESSAGES.values()), "Complete Markdown Kafka example violates the schema")
                        if "replyTo" in data:
                            start = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
                            end = datetime.fromisoformat(data["deadline"].replace("Z", "+00:00"))
                            expected = (45 if data["type"] in {"CREATE_QUOTE", "CREATE_BOOKING", "CANCEL_BOOKING"}
                                        else 20 if data["type"] == "GET_RATING_STATISTICS" else 12)
                            self.assertEqual((end - start).total_seconds(), expected)
        self.assertGreater(count, 0)
        print(f"Validated {count} complete Markdown Kafka examples and all fenced JSON syntax.")

    def test_every_reply_type_has_ok_and_error_examples(self):
        seen = {}
        for message in MESSAGES.values():
            for ex in message.get("examples", []):
                data = ex["payload"]
                if "status" in data:
                    seen.setdefault(data["type"], set()).add(data["status"])
                    if data["status"] == "ERROR":
                        self.assertIn("httpStatus", data["payload"]["error"])
        request_types = {ex["payload"]["type"] for message in MESSAGES.values()
                         for ex in message.get("examples", []) if "replyTo" in ex["payload"]}
        for type_ in request_types:
            with self.subTest(type=type_):
                self.assertEqual(seen.get(type_ + "_RESULT"), {"OK", "ERROR"})

    def test_writes_document_idempotency_conflicts(self):
        codes = {}
        for ex in MESSAGES["BookingResponse"]["examples"]:
            data = ex["payload"]
            if data["status"] == "ERROR":
                codes.setdefault(data["type"], set()).add(data["payload"]["error"]["code"])
        for type_ in ("CREATE_QUOTE_RESULT", "CREATE_BOOKING_RESULT", "CANCEL_BOOKING_RESULT"):
            self.assertIn("IDEMPOTENCY_CONFLICT", codes.get(type_, set()), type_)

    def test_example_price_arithmetic(self):
        samples = list(DOCS.items())
        for directory in ["common", "provider-portal", "customer-portal"]:
            for path in (ROOT / directory).glob("*.md"):
                samples.extend((str(path), json.loads(block[1])) for block in
                               re.finditer(r"```json\s*\n(.*?)\n```", path.read_text(encoding="utf-8"), re.S))
        for source, sample in samples:
            for price in objects(sample):
                if not {"nights", "quantity", "unitPricePerNight", "subtotal", "total"} <= price.keys():
                    continue
                if not isinstance(price["nights"], int):
                    continue  # Schema property definitions are not example values.
                with self.subTest(source=source):
                    self.assertEqual(price["subtotal"]["amountMinor"],
                                     price["unitPricePerNight"]["amountMinor"] * price["nights"] * price["quantity"])
                    discount = price.get("discount", {}).get("amount", {"amountMinor": 0})
                    self.assertEqual(price["total"]["amountMinor"], price["subtotal"]["amountMinor"] - discount["amountMinor"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
