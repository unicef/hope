---
title: Account Attachments
tags:
    - Payments
    - Population
---

# Account Attachments

An **Account Attachment** is a file attached to one of an individual's payment accounts. They hold the **wallet images** from the Ukraine USDC and Nigeria digital currency registrations. The model is `AccountAttachment`, in `src/hope/models/account_attachment.py` under `app_label = "payment"`.

| Field | Notes |
|---|---|
| `account` | FK to `Account`, `CASCADE` |
| `title` | free text, optional — falls back to the file name in `__str__` |
| `file` | `FileField`, stored under `{program_start_year}/ba/{business_area_id}/programs/{program_id}/individuals/{individual_id}/accounts/{account_id}/` (`account_attachment_path`) |
| `extra` | boolean, default `False`. `True` marks a supporting file that does not show the account number, so automated checks skip it |
| `uploaded_at` | `auto_now_add`, also the `ordering` key |
| `created_by` | FK to user, `SET_NULL`. Only the REST upload fills it in — the RDI import, the Aurora parser and the one-time script leave it null |

## Limits

Two limits, both class constants on the model, both enforced in `Model.clean()`, which `save()` calls unconditionally:

- `FILE_LIMIT = 10` attachments per account
- `FILE_SIZE_LIMIT = 10 MB` per file

The two behave differently on update, on purpose:

- **Size is re-checked on every save.** The file stays editable in the Django admin, so an update can swap a small file for an oversized one.
- **The count is checked only when adding** (`self._state.adding`), so attachments on a full account can still be edited.

A third rule, the allowed extension list (`pdf`, `xlsx`, `jpg`, `jpeg`, `png`), is enforced only in `AccountAttachmentUploadSerializer`. That is a UI rule, not a data invariant, so the model ignores it and the admin can store anything.

## REST API

Two nested routers are registered in `src/hope/apps/household/api/urls.py`, under the existing per-program `individuals` route:

```
/api/rest/business-areas/{business_area_slug}/programs/{program_code}
    /individuals/{individual_pk}/accounts/{account_pk}/attachments/
```

| Endpoint | Method | Purpose |
|---|---|---|
| `.../individuals/{individual_pk}/accounts/` | `GET` | list an individual's accounts, attachments prefetched |
| `.../accounts/{account_pk}/` | `GET` | one account |
| `.../accounts/{account_pk}/attachments/` | `POST` | upload (multipart: `file`, optional `title`) |
| `.../attachments/{file_id}/` | `DELETE` | remove |
| `.../attachments/{file_id}/download/` | `GET` | stream as `attachment` |

Both viewsets (`AccountViewSet`, `AccountAttachmentViewSet` in `src/hope/apps/payment/api/views.py`) are gated by `POPULATION_VIEW_INDIVIDUAL_DELIVERY_MECHANISMS_SECTION`.

Attachments also come back read-only on the individual detail payload, through `AccountSerializer.attachments` (`src/hope/apps/household/api/serializers/individual.py`).

### Scoping

Both viewsets use `ProgramVisibilityMixin`, so the queryset is cut down to the caller's program and, when the caller's partner has area limits, to the admin areas they may see. `AccountAttachmentViewSet` declares those paths through `account__individual__household__admin1..3`.

`get_queryset()` is not enough on its own. `CreateModelMixin.create()` never calls it, so an upload would otherwise skip the filtering that `DELETE` and `download` get for free. The account is therefore resolved in `get_serializer_context()` against `_visible_accounts()`, which repeats the program filter and the area-limit filter explicitly, and the serializer takes the account from the context rather than from the request body.

## Import paths

### Aurora - Ukraine USDC and Nigeria digital currency

`UkraineUSDCRegistrationService` and `NigeriaDigitalCurrencyRegistrationService` both extend `DigitalWalletRegistrationMixin` (`src/hope/contrib/aurora/services/digital_wallet_registration_mixin.py`). Each declares its images in `WALLET_IMAGES`, and every image becomes an attachment on the wallet account:

| Form field | Attachment title | `extra` | Ukraine USDC | Nigeria |
|---|---|---|---|---|
| `wallet_num_image_i_f` | Wallet number image | `False` | yes | yes |
| `id_wallet_image_i_f` | ID and wallet image | `True` | yes | yes |
| `wallet_app_image_i_f` | Wallet app image | `True` | no | yes |

A record without a wallet address gets no account, so its images are not stored.

The size check is explicit in the mixin rather than left to the model, so the record fails with a field-keyed `ValidationError` the operator can read.

### RDI API upload

`AccountSerializerUpload` (`src/hope/api/endpoints/rdi/upload.py`) accepts an optional `attachments` array on each account of the `rdi-upload`, `rdi-push` and `rdi-push-lax` endpoints:

```json
{
  "accounts": [
    {
      "type": "bank",
      "number": "123456",
      "attachments": [
        {"title": "Bank statement", "file": "<base64>"}
      ]
    }
  ]
}
```

`file` is base64, the same encoding those endpoints use for photos and documents. One payload can carry any number of attachments per account, so their count is checked against `FILE_LIMIT` up front. The size is checked **before decoding**: base64 packs 3 bytes into 4 characters, so `len(value) * 3 // 4` is enough to reject an oversized blob without ever holding the decoded image in memory. The model then enforces the exact limit once the file exists.

`AccountMixin.save_account` (`src/hope/api/endpoints/rdi/mixin.py`) pops `attachments` off the payload, creates the `PendingAccount`, and writes one `AccountAttachment` per entry, reusing `PhotoMixin.get_photo` to turn the base64 into a file.

`rdi-push-lax-individuals`, `rdi-push-lax-households` and `rdi-push-people` do not take attachments yet. They share `DocumentSerializerLax` and `AccountLaxSerializer` (`src/hope/api/endpoints/rdi/lax.py`), and `AccountLaxSerializer` has no `attachments` field, so the key is ignored if a client sends it.

## Django admin

`AccountAttachmentInline` is a tabular inline on `AccountAdmin`, with `uploaded_at` and `created_by` read-only and a `View` link per row. There is also a standalone `AccountAttachmentAdmin` (`src/hope/admin/account_attachment.py`) — list, search by title, filter by account type and by `extra`, `date_hierarchy` on `uploaded_at`. `extra` is editable in both.

The admin skips the extension allow-list (that rule lives in the API serializer) but **not** the size and count limits, which come from `Model.clean()`.

## What the user sees

The frontend only displays attachments — there is no upload or delete button. On the individual details page, the Accounts card renders each attachment next to the account's data fields (`src/frontend/src/components/population/IndividualAccounts.tsx`). Images (`jpg`, `jpeg`, `png`) open in the existing `PhotoModal`; anything else renders as a download link. The label is the attachment's title, or "Attachment" when the title is empty.

For a Ukraine USDC beneficiary that means two tiles under the wallet account, *Wallet number image* and *ID and wallet image*; a Nigeria digital currency beneficiary also has *Wallet app image*.

The card is only rendered for users holding `POPULATION_VIEW_INDIVIDUAL_DELIVERY_MECHANISMS_SECTION`, the same permission that guards the API.

## Migrations

- `payment/0075_migration.py` — creates the table. Additive only: a new model, two nullable-safe FKs, no change to `Account` or `Individual`.
