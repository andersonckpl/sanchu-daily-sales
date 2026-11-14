# Cloud WhatsApp linking, without sending

This workflow creates a new, dedicated Google Chrome profile on a GitHub
Linux runner. The user approves that linked device by scanning the cropped
WhatsApp QR with their phone. There is no recipient, composer interaction,
attachment or Send action in this code.

The QR artifact refreshes periodically during the seven-minute phone-link
window. Scan the current code from WhatsApp > Settings > Linked Devices >
Link a Device. If a code expires, use the newest QR artifact from the same
active run. QR data and login URLs are never printed in logs.

After the chat-list container becomes visible, Chrome closes to flush state.
Its profile is compressed with caches omitted, then authenticated-encrypted
before upload to this private repository's Actions artifacts. The profile
can contain WhatsApp account/session and synced browser data; plaintext
profiles, message text and contact names are not uploaded separately or logged.
The encryption key is derived with a WhatsApp-specific label from the
existing SANCHU_CLOUD_MASTER_KEY secret. It is not in the archive or source.
Compressed profile size is capped at 32 MB, and encrypted state retention is
two days. QR and status retention are one day. No profile is placed in Git.

A separate job on a new GitHub runner downloads and decrypts this snapshot,
starts Chrome and checks only that the linked chat list appears without a
new QR. It never opens a named chat or sends a message. This proves a cold
runner restoration, not guaranteed indefinite session availability.

The Mac profile, schedule and send history are untouched. Cloud delivery and
its shared duplicate guard remain separate work. A successful link must not
be treated as authorization to resend a scorecard already sent by the Mac.
The authorized India-time window ends on 20 November 2026 inclusive. After
the cloud trial, the user can unlink this Linux device from their phone.
