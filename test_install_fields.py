"""Offline tests for configuration safety. No real HighLevel requests are made."""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import unittest
from unittest import mock
import urllib.error
import urllib.request

import install_fields as installer


LOCATION = "test_location_only"
TOKEN = "test-token-not-a-real-credential"


def load_template():
    return json.loads(Path(__file__).with_name("template.json").read_text(encoding="utf-8"))


def schema():
    return {"object": {
        "id": "test_object", "key": installer.OBJECT_KEY, "locationId": LOCATION,
        "standard": False, "primaryDisplayProperty": installer.PRIMARY_KEY,
    }}


def folder(name=installer.FOLDER_NAME, identifier="test_folder"):
    return {"id": identifier, "name": name, "locationId": LOCATION,
            "objectKey": installer.OBJECT_KEY}


def native_field(definition, index):
    result = copy.deepcopy(definition)
    suffix = result.pop("key")
    result.update({"id": "test_field_" + str(index), "locationId": LOCATION,
                   "objectKey": installer.OBJECT_KEY, "parentId": "test_folder",
                   "fieldKey": installer.OBJECT_KEY + "." + suffix,
                   "showInForms": False})
    return result


def inventory(template, complete=False):
    definitions = template["fields"] if complete else template["fields"][:1]
    return {"folders": [folder()],
            "fields": [native_field(field, i) for i, field in enumerate(definitions)]}


class MemoryClient:
    """A fake configuration service that rejects every non-configuration write."""

    def __init__(self, template, complete=False):
        self.schema = schema()
        self.inventory = inventory(template, complete)
        self.writes = []

    def inspect(self):
        return copy.deepcopy(self.schema), copy.deepcopy(self.inventory)

    def request(self, method, path, body=None):
        if method != "POST" or path not in {"/custom-fields", "/custom-fields/folder"}:
            raise AssertionError("Unexpected request: " + method + " " + path)
        self.writes.append((method, path, copy.deepcopy(body)))
        if path == "/custom-fields/folder":
            created = dict(body, id="created_test_folder")
            self.inventory["folders"].append(created)
            return copy.deepcopy(created)
        created = dict(body, id="created_test_field_" + str(len(self.writes)))
        self.inventory["fields"].append(created)
        return {"field": copy.deepcopy(created)}


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.template = load_template()
        self.schema = schema()
        self.inventory = inventory(self.template)

    def plan(self):
        return installer.build_plan(self.template, self.schema, self.inventory, LOCATION)

    def test_native_shell_plans_sixteen_fields_without_mutating_inputs(self):
        original = copy.deepcopy((self.template, self.schema, self.inventory))
        plan = self.plan()
        self.assertEqual(len(plan["missing_fields"]), 16)
        self.assertEqual(plan["existing_names"], ["First"])
        self.assertFalse(plan["create_folder"])
        self.assertEqual(plan["folder_id"], "test_folder")
        self.assertNotIn("first", [field["key"] for field in plan["missing_fields"]])
        self.assertEqual((self.template, self.schema, self.inventory), original)

    def test_completed_install_has_no_pending_creates(self):
        self.inventory = inventory(self.template, complete=True)
        plan = self.plan()
        self.assertEqual(plan["missing_fields"], [])
        self.assertFalse(plan["create_folder"])
        self.assertEqual(len(plan["existing_names"]), 17)

    def test_wrong_location_object_or_primary_is_rejected(self):
        for key, value in (("locationId", "another_location"),
                           ("key", "custom_objects.something_else"),
                           ("primaryDisplayProperty", installer.OBJECT_KEY + ".last")):
            with self.subTest(key=key):
                self.schema = schema()
                self.schema["object"][key] = value
                with self.assertRaises(installer.SetupError):
                    self.plan()

    def test_wrong_field_or_folder_scope_is_rejected(self):
        for collection in ("fields", "folders"):
            with self.subTest(collection=collection):
                self.inventory = inventory(self.template)
                self.inventory[collection][0]["locationId"] = "another_location"
                with self.assertRaises(installer.SetupError):
                    self.plan()

    def test_duplicate_field_and_ambiguous_folder_are_rejected(self):
        self.inventory["fields"].append(copy.deepcopy(self.inventory["fields"][0]))
        with self.assertRaises(installer.SetupError):
            self.plan()
        self.inventory = inventory(self.template)
        self.inventory["folders"].append(folder(identifier="second_folder"))
        with self.assertRaises(installer.SetupError):
            self.plan()

    def test_same_label_under_a_different_key_is_a_conflict(self):
        last = native_field(self.template["fields"][1], 1)
        last["fieldKey"] = installer.OBJECT_KEY + ".different_last"
        self.inventory["fields"].append(last)
        with self.assertRaisesRegex(installer.SetupError, "different key"):
            self.plan()

    def test_native_dropdown_ids_can_differ_but_choices_must_match(self):
        definition = next(f for f in self.template["fields"] if f["key"] == "lis")
        existing = native_field(definition, 50)
        for i, option in enumerate(existing["options"]):
            option["key"] = "native_option_" + str(i)
        self.inventory["fields"].append(existing)
        self.assertEqual(len(self.plan()["missing_fields"]), 15)
        existing["options"].pop()
        with self.assertRaisesRegex(installer.SetupError, "dropdown choices differ"):
            self.plan()

    def test_date_time_requires_explicit_date_only_mode(self):
        definition = next(f for f in self.template["fields"] if f["key"] == "dob")
        existing = native_field(definition, 50)
        existing["dataType"] = "DATE_TIME"
        self.inventory["fields"].append(existing)
        with self.assertRaises(installer.SetupError):
            self.plan()
        existing["dateTimeValidation"] = {"inputType": "date_and_time"}
        with self.assertRaises(installer.SetupError):
            self.plan()
        existing["dateTimeValidation"]["inputType"] = "date_only"
        self.assertEqual(len(self.plan()["missing_fields"]), 15)

    def test_unknown_response_envelope_is_not_treated_as_empty(self):
        for response in ({}, {"fields": [], "folders": None}, {"data": self.inventory}):
            with self.subTest(response=list(response)):
                with self.assertRaises(installer.SetupError):
                    installer.build_plan(self.template, self.schema, response, LOCATION)


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.template = load_template()

    def test_apply_twice_creates_only_missing_fields_once(self):
        client = MemoryClient(self.template)
        for _ in range(2):
            current_schema, current_inventory = client.inspect()
            plan = installer.build_plan(self.template, current_schema, current_inventory, LOCATION)
            with contextlib.redirect_stdout(io.StringIO()):
                installer.apply_plan(client, self.template, plan)
        self.assertEqual(len(client.writes), 16)
        self.assertTrue(all(path == "/custom-fields" for _, path, _ in client.writes))
        self.assertEqual(len(client.inventory["fields"]), 17)
        self.assertTrue(all(body["showInForms"] is False for _, _, body in client.writes))

    def test_folder_is_created_once_without_moving_primary_field(self):
        client = MemoryClient(self.template)
        client.inventory["folders"][0]["name"] = "Original primary field folder"
        original_primary = copy.deepcopy(client.inventory["fields"][0])
        for _ in range(2):
            state, fields = client.inspect()
            plan = installer.build_plan(self.template, state, fields, LOCATION)
            with contextlib.redirect_stdout(io.StringIO()):
                installer.apply_plan(client, self.template, plan)
        self.assertEqual(sum(path == "/custom-fields/folder" for _, path, _ in client.writes), 1)
        self.assertEqual(client.inventory["fields"][0], original_primary)

    def test_late_conflict_stops_apply_before_any_write(self):
        client = MemoryClient(self.template)
        county = native_field(self.template["fields"][-1], 99)
        county["dataType"] = "NUMERICAL"
        client.inventory["fields"].append(county)
        with mock.patch.object(installer, "APIClient", return_value=client), \
                mock.patch.dict(os.environ, {"GHL_TOKEN": TOKEN}), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            result = installer.main(["--apply", "--location", LOCATION, "--yes"])
        self.assertEqual(result, 1)
        self.assertEqual(client.writes, [])
        self.assertIn("County", errors.getvalue())
        self.assertNotIn(TOKEN, errors.getvalue())

    def test_check_mode_cannot_write(self):
        client = MemoryClient(self.template)
        with mock.patch.object(installer, "APIClient", return_value=client), \
                mock.patch.dict(os.environ, {"GHL_TOKEN": TOKEN}), \
                contextlib.redirect_stdout(io.StringIO()):
            result = installer.main(["--check", "--location", LOCATION])
        self.assertEqual(result, 0)
        self.assertEqual(client.writes, [])

    def test_partial_apply_reports_partial_setup_and_stops(self):
        class PartialClient(MemoryClient):
            def request(self, method, path, body=None):
                result = super().request(method, path, body)
                if len(self.writes) == 2:
                    raise installer.SetupError("Simulated interrupted response.")
                return result

        client = PartialClient(self.template)
        with mock.patch.object(installer, "APIClient", return_value=client), \
                mock.patch.dict(os.environ, {"GHL_TOKEN": TOKEN}), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            result = installer.main(["--apply", "--location", LOCATION, "--yes"])
        self.assertEqual(result, 1)
        self.assertEqual(len(client.writes), 2)
        self.assertIn("Partial setup may exist", errors.getvalue())
        self.assertIn("--check", errors.getvalue())
        self.assertNotIn("no changes made", errors.getvalue().lower())

    def test_offline_plan_needs_neither_credentials_nor_network(self):
        for args in ([], ["--plan"]):
            with self.subTest(args=args), \
                    mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(installer, "APIClient", side_effect=AssertionError("Network attempted")), \
                    mock.patch.object(installer.getpass, "getpass", side_effect=AssertionError("Token requested")), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(installer.main(args), 0)
            self.assertIn("OFFLINE PLAN", output.getvalue())
            self.assertIn("LEP (Monthly)", output.getvalue())

    def test_http_error_never_echoes_server_body_or_token(self):
        client = installer.APIClient(TOKEN, LOCATION)
        client.opener = mock.Mock()
        client.opener.open.side_effect = urllib.error.HTTPError(
            installer.API_ORIGIN, 403, TOKEN, {}, io.BytesIO(TOKEN.encode()))
        with self.assertRaises(installer.SetupError) as error:
            client.request("GET", "/objects/test")
        self.assertIn("HTTP 403", str(error.exception))
        self.assertNotIn(TOKEN, str(error.exception))
        self.assertEqual(client.opener.open.call_count, 1)

    def test_ambiguous_create_failure_is_not_retried(self):
        client = installer.APIClient(TOKEN, LOCATION)
        client.opener = mock.Mock()
        client.opener.open.side_effect = TimeoutError(TOKEN)
        with self.assertRaises(installer.SetupError) as error:
            client.request("POST", "/custom-fields", {"name": "Test configuration"})
        self.assertIn("run --check", str(error.exception))
        self.assertNotIn(TOKEN, str(error.exception))
        self.assertEqual(client.opener.open.call_count, 1)

    def test_redirect_destination_is_rejected(self):
        request = urllib.request.Request(installer.API_ORIGIN + "/custom-fields",
                                         headers={"Authorization": "Bearer " + TOKEN})
        with self.assertRaisesRegex(installer.SetupError, "redirect rejected"):
            installer.RejectRedirects().redirect_request(
                request, None, 302, "Found", {}, "https://untrusted.invalid/")


if __name__ == "__main__":
    unittest.main()
