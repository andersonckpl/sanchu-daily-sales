# Link visibly on the Mac, then check restoration once

Cloud downloads and image generation are verified. WhatsApp delivery is not yet
enabled in the cloud. The existing Mac automation continues unchanged.

## On your Mac

1. Download this private repository using **Code > Download ZIP**, then unzip it.
2. Open Terminal. Type `bash ` (with a trailing space), drag
   `export_whatsapp_for_cloud.sh` from the unzipped folder into Terminal, then press Return.
3. The helper uses a separate environment under
   `~/Library/Application Support/SanchuCloudWhatsAppLink/.venv`. It does not touch
   your existing automation environments or browser profiles.
   The installer updates pip only in that separate environment and accepts prebuilt
   packages only. Intel Macs use cryptography 48.0.1; cloud Linux keeps 50.0.2.
   It will stop instead of attempting a Rust/OpenSSL source build.
4. It reads the existing `SANCHU_CLOUD_MASTER_KEY.txt` from Downloads. If absent,
   it asks for that same key with hidden input. Do not send the key in chat or upload it.
5. In the new visible Chrome window, link the sending WhatsApp account ending
   **0015** using the phone's **Linked devices > Link a device**. QR or phone-number
   linking happens directly in this live window. Do not send anything.
6. Wait for WhatsApp to finish loading, confirm the account, return to Terminal,
   and type `LINKED`. Keep Chrome open until the helper closes it.
7. Success prints `EXPORTED` and creates
   `Sanchu_WhatsApp_Cloud_Session.fernet` on Desktop. This is encrypted auth state;
   no plaintext state file is created. Do not modify or rename it.

## Upload and one manual check

1. In the private GitHub repository, open **encrypted/**, choose **Add file > Upload
   files**, and upload only `Sanchu_WhatsApp_Cloud_Session.fernet`. Commit to main.
   Never upload the encryption key, browser profile, or unencrypted login files.
2. Open **Actions > WhatsApp portable session check (no send) > Run workflow**.
   Use main and run it once, within 48 hours of export. There are no automatic triggers.
3. This checks for the authenticated chat-list container only. It does not inspect
   recipients, upload an image, send messages, or change the schedule/ledger.
4. Success keeps a small result and encrypted refreshed state for two days.
   Failure stops without retrying. Share only the result/status; don't share auth state.

Portable cookies, local storage and IndexedDB are a supported Playwright mechanism,
but WhatsApp restoration across operating systems remains unverified until this
test passes. Some app-specific state may not transfer. A successful restoration
still does not prove end-to-end image delivery or recurring session durability.

## If the cloud test times out

Do not rerun it blindly. Run `bash check_whatsapp_export.sh` on the original Mac
with the encrypted Desktop export still present. This reads the same export into
a fresh visible Chrome context without using existing profiles. Do not link again
in that window. After the bounded wait, report whether it shows CHATS, LINK or
LOADING. The check changes no export files, send history or schedules and starts
no GitHub jobs. Local restoration passing still does not establish Linux compatibility.

Both modes stop outside the authorized window ending 20 November 2026 IST.
Cloud sending requires a later separately verified recipient, duplicate-delivery
ledger, final send test and controlled schedule cutover. Do not disable the Mac job yet.
