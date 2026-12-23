
## Barcodes and scanning (v3.1)
- Every product has a barcode (EAN-13, generated automatically; existing databases are upgraded on start-up).
- Products > "Print labels", or open a product > "Print label".
- Scan page: look up items, record sales or receive stock by scanning. USB/Bluetooth scanners work as a keyboard.
- Critical-stock pop-up appears every time the Dashboard is opened (including clicking Dashboard while already on it) if any product is critical.
- Every scan on the Scan page shows a pop-up with the action taken (look-up, sale, stock received, unknown code or error), the old and new stock level and any stock warning.

## Login, e-mail verification and roles (v3.2)
- Everything except the login screen needs an account. The FIRST account created becomes the admin; later accounts are staff.
- Register with name, e-mail and password (8+ characters). A 6-digit code is e-mailed and must be entered once to verify the address. Codes expire after 15 minutes.
- If no e-mail account is set up, the code is printed in the terminal window running the app and saved in data/outbox.log (fine for demos).
- To send real e-mails, copy email_config.example.json to data/email_config.json and fill it in (for Gmail use an app password).
- Admins can delete records, manage roles and read the audit log (Users & Audit page). Staff can do everything else.
