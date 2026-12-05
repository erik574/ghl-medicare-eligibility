#!/usr/bin/env python3
"""Install empty GHL object fields. Default: offline plan; never creates records."""

import argparse
import copy
import getpass
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

API_ORIGIN = "https://services.leadconnectorhq.com"
OBJECT_KEY = "custom_objects.medicare_eligibility"
PRIMARY_KEY = OBJECT_KEY + ".first"
FOLDER_NAME = "Medicare Eligibility Info"
API_VERSION = "v3"
TIMEOUT_SECONDS = 25
MAX_RESPONSE_BYTES = 2_000_000
FIELD_TYPES = {"TEXT", "LARGE_TEXT", "NUMERICAL", "MONETORY", "DATE", "SINGLE_OPTIONS"}


class SetupError(Exception):
    """A safe, user-facing setup failure."""


def require(condition, message):
    if not condition:
        raise SetupError(message)


def clean_string(value):
    return isinstance(value, str) and bool(value) and not any(ord(c) < 32 for c in value)


def option_labels(options, where):
    require(isinstance(options, list) and options, f"Invalid options for {where}.")
    require(all(isinstance(o, dict) and clean_string(o.get("key"))
                and clean_string(o.get("label")) for o in options),
            f"Incomplete option metadata for {where}.")
    keys, labels = [o["key"] for o in options], [o["label"] for o in options]
    require(len(set(keys)) == len(keys) and len(set(labels)) == len(labels),
            f"Duplicate option keys or labels for {where}.")
    return set(labels)


def validate_template(template):
    require(isinstance(template, dict), "Template must be a JSON object.")
    obj, folder, fields = template.get("object"), template.get("folder"), template.get("fields")
    require(isinstance(obj, dict) and obj.get("key") == OBJECT_KEY
            and obj.get("primaryFieldKey") == "first", "Unexpected template object or primary key.")
    require(isinstance(folder, dict) and folder.get("name") == FOLDER_NAME,
            "Unexpected template folder.")
    require(isinstance(fields, list) and len(fields) == 17, "Template must contain exactly 17 fields.")
    keys, names = set(), set()
    for field in fields:
        require(isinstance(field, dict), "Invalid field definition.")
        key, name = field.get("key"), field.get("name")
        require(isinstance(key, str) and re.fullmatch(r"[a-z][a-z0-9_]*", key), "Invalid field key.")
        require(clean_string(name) and len(name) <= 100, "Invalid field name.")
        require(key not in keys and name not in names, "Duplicate template field key or name.")
        require(field.get("dataType") in FIELD_TYPES, f"Unsupported type for {name}.")
        for attr in ("description", "placeholder"):
            require(attr not in field or isinstance(field[attr], str), f"Invalid {attr} for {name}.")
        if field["dataType"] == "SINGLE_OPTIONS":
            option_labels(field.get("options"), name)
        else:
            require("options" not in field, f"Unexpected options for {name}.")
        keys.add(key)
        names.add(name)
    first = next((f for f in fields if f["key"] == "first"), None)
    require(first and first["name"] == "First" and first["dataType"] == "TEXT",
            "Primary field must be First / first / TEXT.")
    return template


def compatible_field(existing, desired):
    """Return a reason for incompatibility, or None. Never changes metadata."""
    if existing.get("name") != desired["name"]:
        return "name differs"
    actual, expected = existing.get("dataType"), desired["dataType"]
    validation = existing.get("dateTimeValidation")
    date_only = (expected == "DATE" and actual == "DATE_TIME"
                 and isinstance(validation, dict) and validation.get("inputType") == "date_only")
    if actual != expected and not date_only:
        return "type differs or date-only mode is unverified"
    if expected == "SINGLE_OPTIONS":
        try:
            if option_labels(existing.get("options"), desired["name"]) != option_labels(desired["options"], desired["name"]):
                return "dropdown choices differ"
        except SetupError:
            return "dropdown option metadata is incomplete or ambiguous"
    return None


def build_plan(template, schema_response, inventory_response, location_id):
    """Pure preflight: validate all configuration and plan only missing fields/folder."""
    validate_template(template)
    require(isinstance(schema_response, dict) and isinstance(schema_response.get("object"), dict),
            "Unexpected object-schema response envelope.")
    obj = schema_response["object"]
    require(obj.get("key") == OBJECT_KEY and obj.get("locationId") == location_id
            and obj.get("standard") is False and clean_string(obj.get("id")),
            "Object identity/location mismatch.")
    require(obj.get("primaryDisplayProperty") == PRIMARY_KEY,
            "Object primary property must be custom_objects.medicare_eligibility.first.")
    require(isinstance(inventory_response, dict) and isinstance(inventory_response.get("fields"), list)
            and isinstance(inventory_response.get("folders"), list),
            "Unexpected fields/folders response envelope.")
    prefix = obj["primaryDisplayProperty"].rsplit(".", 1)[0]
    fields, folders = inventory_response["fields"], inventory_response["folders"]
    indexed, ids = {}, set()
    for field in fields:
        require(isinstance(field, dict) and clean_string(field.get("id"))
                and field.get("objectKey") == obj["key"] and field.get("locationId") == location_id
                and clean_string(field.get("fieldKey")) and field["fieldKey"].startswith(prefix + ".")
                and clean_string(field.get("name")) and clean_string(field.get("dataType"))
                and clean_string(field.get("parentId")), "Incomplete or mismatched field metadata.")
        require(field["fieldKey"] not in indexed and field["id"] not in ids,
                "Duplicate field identity.")
        indexed[field["fieldKey"]] = field
        ids.add(field["id"])
    matches, folder_ids = [], set()
    for folder in folders:
        require(isinstance(folder, dict) and clean_string(folder.get("id"))
                and folder.get("objectKey") == obj["key"] and folder.get("locationId") == location_id
                and clean_string(folder.get("name")), "Incomplete or mismatched folder metadata.")
        require(folder["id"] not in folder_ids, "Duplicate folder identity.")
        folder_ids.add(folder["id"])
        if folder["name"] == FOLDER_NAME:
            matches.append(folder)
    require(len(matches) <= 1, "More than one Medicare Eligibility Info folder exists.")
    missing, existing_names, conflicts = [], [], []
    for desired in template["fields"]:
        full_key = prefix + "." + desired["key"]
        existing = indexed.get(full_key)
        if any(f["name"] == desired["name"] and f["fieldKey"] != full_key for f in fields):
            conflicts.append(desired["name"] + ": name already belongs to a different key")
        if existing is None:
            if desired["key"] == "first":
                conflicts.append("First: native primary field is missing")
            else:
                missing.append(dict(copy.deepcopy(desired), fieldKey=full_key))
        else:
            reason = compatible_field(existing, desired)
            if reason:
                conflicts.append(desired["name"] + ": " + reason)
            existing_names.append(desired["name"])
    require(not conflicts, "Configuration conflicts:\n- " + "\n- ".join(conflicts))
    return {"location_id": location_id, "object_key": obj["key"], "missing_fields": missing,
            "existing_names": existing_names, "folder_id": matches[0]["id"] if matches else None,
            "create_folder": bool(missing and not matches)}


class RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SetupError("API redirect rejected; no request was sent to the redirect destination.")


class APIClient:
    def __init__(self, token, location_id):
        require(clean_string(token) and token == token.strip(), "Invalid token format.")
        self.token, self.location_id = token, location_id
        self.opener = urllib.request.build_opener(RejectRedirects())

    def request(self, method, path, body=None):
        require(method in {"GET", "POST"} and path.startswith("/") and not path.startswith("//")
                and not urllib.parse.urlsplit(path).netloc, "Unsupported API request.")
        data = json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(API_ORIGIN + path, data=data, method=method, headers={
            "Authorization": "Bearer " + self.token, "Version": API_VERSION,
            "Accept": "application/json", "Content-Type": "application/json"})
        ambiguous = " A create may have completed; run --check before retrying." if method == "POST" else ""
        try:
            with self.opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                require(response.status == (201 if method == "POST" else 200), "Unexpected API status." + ambiguous)
                require(len(raw) <= MAX_RESPONSE_BYTES, "API response exceeded the size limit." + ambiguous)
                result = json.loads(raw)
                require(isinstance(result, dict), "Unexpected API JSON envelope." + ambiguous)
                return result
        except urllib.error.HTTPError as exc:
            raise SetupError(f"HighLevel returned HTTP {exc.code}. No automatic retry was attempted." + ambiguous) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise SetupError("API connection failed or timed out." + ambiguous) from None
        except (ValueError, UnicodeError):
            raise SetupError("API returned unreadable JSON." + ambiguous) from None

    def inspect(self):
        query = urllib.parse.urlencode({"locationId": self.location_id})
        key = urllib.parse.quote(OBJECT_KEY, safe="")
        return (self.request("GET", "/objects/" + key + "?" + query),
                self.request("GET", "/custom-fields/object-key/" + key + "?" + query))


def apply_plan(client, template, plan):
    folder_id = plan["folder_id"]
    if plan["create_folder"]:
        folder = client.request("POST", "/custom-fields/folder", {
            "objectKey": plan["object_key"], "locationId": plan["location_id"], "name": FOLDER_NAME})
        require(clean_string(folder.get("id")) and folder.get("objectKey") == plan["object_key"]
                and folder.get("locationId") == plan["location_id"] and folder.get("name") == FOLDER_NAME,
                "Unexpected folder-create result; run --check before retrying.")
        folder_id = folder["id"]
        print("Created folder: " + FOLDER_NAME)
    for desired in plan["missing_fields"]:
        require(clean_string(folder_id), "No verified destination folder; stopping.")
        body = {"locationId": plan["location_id"], "objectKey": plan["object_key"],
                "parentId": folder_id, "fieldKey": desired["fieldKey"], "showInForms": False,
                "name": desired["name"], "dataType": desired["dataType"]}
        for attr in ("description", "placeholder", "options"):
            if attr in desired:
                body[attr] = desired[attr]
        receipt = client.request("POST", "/custom-fields", body)
        field = receipt.get("field")
        require(isinstance(field, dict) and clean_string(field.get("id"))
                and field.get("locationId") == plan["location_id"] and field.get("objectKey") == plan["object_key"]
                and field.get("fieldKey") == desired["fieldKey"] and field.get("parentId") == folder_id
                and compatible_field(field, desired) is None,
                "Unexpected field-create result; run --check before retrying.")
        print("Created field: " + desired["name"])
    schema, inventory = client.inspect()
    verified = build_plan(template, schema, inventory, plan["location_id"])
    require(not verified["missing_fields"], "Final verification found missing fields; run --check.")
    print("Verified: all 17 fields are present and compatible. No client records were created.")


def manual_steps():
    print("\nRemaining native GHL setup:")
    print("1. Add the Contact association in Settings > Objects > Medicare Eligibility > Associations.")
    print("   Allow one Contact per eligibility record, and many eligibility records per Contact.")
    print("2. Arrange columns in template order and include the Contact association column.")
    print("3. Save All Records, Unmatched (Contact is empty), and Matched (Contact is not empty).")
    print("   Use the native association filter when available; verify each saved view.")
    print("This installer does not configure the MARx extension, Cloud Run, or saved views.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Offline plan (default); no token or network.")
    mode.add_argument("--check", action="store_true", help="Read-only live configuration check.")
    mode.add_argument("--apply", action="store_true", help="Create missing folder and fields only.")
    parser.add_argument("--location", help="Exact destination HighLevel sub-account ID.")
    parser.add_argument("--yes", action="store_true", help="Skip target confirmation for --apply.")
    args = parser.parse_args(argv)
    if args.yes and not args.apply:
        parser.error("--yes is only valid with --apply")
    if (args.check or args.apply) and not args.location:
        parser.error("--location is required for --check and --apply")
    if args.location and not re.fullmatch(r"[A-Za-z0-9_-]+", args.location):
        parser.error("--location must be an account ID, not a URL")
    apply_started = False
    try:
        template = validate_template(json.loads(Path(__file__).with_name("template.json").read_text(encoding="utf-8")))
        if not (args.check or args.apply):
            print("OFFLINE PLAN — no network requests or changes.")
            print("Prerequisite: create Medicare Eligibility natively with primary First / first / TEXT.")
            print("Object key: " + OBJECT_KEY)
            for i, field in enumerate(template["fields"], 1):
                print(f"{i:2}. {field['name']} ({field['dataType']})")
            print("The primary stays untouched; up to 16 missing fields and one folder can be created.")
            manual_steps()
            return 0
        print("Target sub-account: " + args.location)
        print("Object: " + OBJECT_KEY)
        token = os.environ.get("GHL_TOKEN")
        if not token:
            require(sys.stdin.isatty(), "Set GHL_TOKEN or run interactively for a hidden token prompt.")
            token = getpass.getpass("Private Integration token (hidden): ")
        client = APIClient(token, args.location)
        schema, inventory = client.inspect()
        plan = build_plan(template, schema, inventory, args.location)
        print(f"Compatible fields: {len(plan['existing_names'])}; missing fields: {len(plan['missing_fields'])}.")
        print("Folder: " + ("create " + FOLDER_NAME if plan["create_folder"] else "reuse existing / no creation needed"))
        for field in plan["missing_fields"]:
            print("Missing: " + field["name"])
        if args.check:
            print("Read-only check complete. No changes made.")
        else:
            if plan["missing_fields"] and not args.yes:
                require(sys.stdin.isatty(), "Use an interactive terminal to confirm, or pass --yes.")
                require(input("Type the target sub-account ID to confirm creation: ").strip() == args.location,
                        "Confirmation did not match; no changes made.")
            apply_started = True
            apply_plan(client, template, plan)
        manual_steps()
        return 0
    except (SetupError, OSError, json.JSONDecodeError) as exc:
        print("Setup stopped: " + str(exc), file=sys.stderr)
        if apply_started:
            print("Partial setup may exist. Run --check before rerunning --apply.", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("Setup cancelled.", file=sys.stderr)
        if apply_started:
            print("Partial setup may exist. Run --check before rerunning --apply.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
