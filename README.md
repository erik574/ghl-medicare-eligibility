# Medicare Eligibility for HighLevel

**[Download the complete setup ZIP](https://github.com/erik574/ghl-medicare-eligibility/archive/refs/heads/main.zip)**

A reusable, empty **native HighLevel Custom Object** setup for Medicare eligibility captures. Each recipient installs the structure in their own HighLevel sub-account. The finished view lives inside HighLevel; no separately hosted app or branded dashboard is required.

## What is included

- A portable definition of the **Medicare Eligibility** object and its 17 fields.
- A Python script that checks an existing object and creates missing fields and their folder.
- Native setup instructions for the **Contact association** and **All Records, Unmatched, Matched** lists.
- Field keys that a separately configured capture integration can map to.

This repository contains configuration only: **no clients, MARx captures, tokens or account-specific IDs**. Downloading it does not install anything. It is not a HighLevel Snapshot import file. **Ctrl+Shift+E, the browser extension, and the Google Cloud Shell/data-transfer pipeline are not included.**

## Download and prepare

The public GitHub download requires no GitHub login. Choose **Code → Download ZIP** and extract the ZIP. If using the optional script, open a terminal in the extracted folder; Google Cloud Shell or a computer with Python 3 works.

A sub-account admin with permission to manage **Custom Objects and Custom Fields** can reproduce this setup manually. The optional script also needs **Private Integrations** access, which a CRM provider may restrict separately. An Admin role alone does not guarantee that access. Neither route uses agency Snapshot permissions.

## 1. Create the native object shell

In the destination HighLevel sub-account, open **Settings → Objects → Add Custom Object** and use:

| Setting | Value |
|---|---|
| Singular name | Medicare Eligibility |
| Plural name | Medicare Eligibility |
| Object key | `custom_objects.medicare_eligibility` |
| Description | MARx captures and eligibility details (unmatched and matched) |
| Primary display field | First |
| Primary field type | Single line / Text |
| Primary field key | `first` |
| Unique | Off |

HighLevel may add the `custom_objects.` prefix automatically. Verify the final object key on its details page. The full primary field key should end in `.first`. If this object already exists, keep it and check its details; do not create a duplicate.

Object creation stays in the native UI because HighLevel's published object-creation authentication requirements are inconsistent. The installer begins with an existing object and uses the documented sub-account field APIs.

### Manual field setup alternative

If Private Integrations is unavailable, skip steps 2 and 3. In **Settings → Custom Fields**, select **Medicare Eligibility**, create the **Medicare Eligibility Info** folder, and add the remaining 16 fields using the names, keys and types in the table below. Keep the existing primary **First** field. Field descriptions and option keys are in `template.json`.

For the single-select dropdowns, use these labels in order:

- **Medicaid:** No, Yes, QMB, QMB+, SLMB, SLMB+, QI, QDWI, FBDE, Unknown, Other.
- **LIS:** No, L1, L2, L3, Unknown.
- **Part D:** Yes, No, Unknown.

Use **Date-only** for DOB, A Effective and B Effective, preserve identifier fields as text, then continue to step 4.

## 2. Create a Private Integration token

In the same destination sub-account, open **Settings → Private Integrations** and create a token with only these scopes:

```text
objects/schema.readonly
locations/customFields.readonly
locations/customFields.write
```

Copy that sub-account's **Location ID** from Settings → Business Profile (or the `/location/…/` portion of its URL). Keep the token private. The script prompts for it with hidden input; do not paste it into this repository or put it in a command-line argument. No contact-record, object-record or association-record access is needed.

## 3. Preview, check and install fields

Run these commands from the extracted project folder. Replace `YOUR_LOCATION_ID` with the destination Location ID.

```bash
python3 install_fields.py --plan
python3 install_fields.py --check --location YOUR_LOCATION_ID
python3 install_fields.py --apply --location YOUR_LOCATION_ID
```

`--plan` is an offline preview. `--check` reads configuration without changing it. `--apply` creates missing fields and reuses matching existing fields. Conflicting keys, types or options need review; the installer does not overwrite existing fields to resolve them. The primary **First** field created in step 1 is reused.

The field folder is **Medicare Eligibility Info**. Confirm that **DOB, A Effective and B Effective** display as dates only; if the API's `DATE` fields render differently, select **Date-only** in their native field settings. **SSN** is a plain text field intended for a masked value; the field does not automatically mask incoming data. Never infer an SSN from a MARx claim number. **LEP (Monthly)** holds a dollar amount, and **Possible SEP** requires manual verification.

## 4. Finish the association and saved views in HighLevel

### Contact association

Open **Settings → Objects → Medicare Eligibility → Associations**. Create an association with **Contacts**, using a pair of labels:

- Label for Medicare Eligibility: **Eligibility Captures**
- Label for Contacts: **Contact**

Configure the relationship so the preview confirms both directions:

> A Medicare Eligibility can be associated to **1 Contact**.
>
> A Contact can be associated to **many Medicare Eligibility**.

If this association already exists, verify its limits instead of creating another. The public association API does not document writable relationship-limit inputs, so this step remains in the native UI.

### Table columns

Open **Medicare Eligibility → Manage fields**. Use this order in all three saved lists:

| # | Column | Field key suffix | Type |
|---|---|---|---|
| 1 | First | `first` | Text; primary display |
| 2 | Last | `last` | Text |
| 3 | DOB | `dob` | Date-only |
| 4 | ZIP | `zip` | Text |
| 5 | MBI | `mbi` | Text |
| 6 | SSN | `ssn` | Text; masked input only |
| 7 | Medicaid | `medicaid` | Single-select |
| 8 | LIS | `lis` | Single-select |
| 9 | Part D | `part_d` | Single-select |
| 10 | LEP (Monthly) | `lep_monthly` | Monetary |
| 11 | A Effective | `a_effective` | Date-only |
| 12 | B Effective | `b_effective` | Date-only |
| 13 | Plan Name (Current) | `plan_name_current` | Text |
| 14 | Prior Plan Name | `prior_plan_name` | Text |
| 15 | Possible SEP | `possible_sep` | Text |
| 16 | Address | `address` | Text |
| 17 | County | `county` | Text |
| 18 | Contact (Associated Contacts) | Association, not a field | Association |

Use approximately 100 px per ordinary column and 120 px for Contact, adjusting as needed. The native table scrolls horizontally; the built-in **All** list may also remain present.

### Saved lists

Set **Created At → descending** for every list. Configure each filter, then click **+ List** (or **Save as New SmartList**) and save with the following name:

| List name | Filter |
|---|---|
| All Records | None |
| Unmatched | Contact (Associated Contacts) **Is empty** |
| Matched | Contact (Associated Contacts) **Is not empty** |

HighLevel's public documentation does not expose a Custom Object SmartList configuration API. The association and view sections of `template.json` are setup specifications, **not API request payloads**. Native list-sharing links apply within the same sub-account; distributing this repository lets another account rebuild the empty structure.

## Connecting capture later

Map parsed source values to the keys in `template.json`, using the field prefix returned by the destination account. Keep each destination's credentials and identifiers outside the shared project. The capture integration must separately handle record creation, contact matching and unmatched captures. This installer neither reads nor writes beneficiary records.

## Validation

Run the included offline tests with `python3 -m unittest -v test_install_fields.py`. They cover field creation, repeated runs, conflicting configuration, account checks, credential-safe errors and interrupted setup. The tests use simulated API responses. This release has not been tested by running the installer against a live HighLevel account; the native setup instructions describe the configuration already built in HighLevel.

## Official documentation

- [Create and edit Custom Objects](https://help.gohighlevel.com/support/solutions/articles/155000003897)
- [Get object schema](https://marketplace.gohighlevel.com/docs/ghl/objects/get-object-schema-by-key/index.html) and [create-object API](https://marketplace.gohighlevel.com/docs/ghl/objects/create-custom-object-schema/)
- [Custom fields by object](https://marketplace.gohighlevel.com/docs/ghl/custom-fields/get-custom-fields-by-object-key/), [create folder](https://marketplace.gohighlevel.com/docs/ghl/custom-fields/create-custom-field-folder/) and [create field](https://marketplace.gohighlevel.com/docs/ghl/custom-fields/create-custom-field/)
- [Private Integration tokens](https://marketplace.gohighlevel.com/docs/Authorization/PrivateIntegrationsToken/index.html)
- [Association API](https://marketplace.gohighlevel.com/docs/ghl/associations/create-association/index.html) and [native association limits](https://help.gohighlevel.com/support/solutions/articles/155000005346-association-limits)
- [Custom Object SmartLists](https://help.gohighlevel.com/support/solutions/articles/155000005147)
