╔══════════════════════════════════════════════════════════════════╗
║          B L A S T W A V E   S E N D E R  v1.0                  ║
║     High-speed bulk email sender — No license needed             ║
╚══════════════════════════════════════════════════════════════════╝

HOW TO USE
──────────
1. Open Command Prompt in this folder
2. Run:  blastwave.exe yourlist.txt

That's it. No installation. No license. Just send.


FIRST TIME SETUP
────────────────
Before your first send, run:

   blastwave.exe --setup

This creates all config files and templates. Then:

  1. Edit  config\email_config.json   — your settings
  2. Edit  config\smtp_config.json    — your SMTP server
  3. Edit  letter_html.html           — your email HTML
  4. Run:  blastwave.exe yourlist.txt


RESUME A STOPPED CAMPAIGN
──────────────────────────
blastwave.exe yourlist.txt --resume

Skips emails already in done.txt (auto-tracked).


FOLDER STRUCTURE
────────────────
blastwave.exe              ← The sender (run this)
letter.txt                 ← Plain text email template
letter_html.html           ← HTML email template
embedded.html              ← Embedded image template
done.txt                   ← Auto-created: tracks sent emails
yourlist.txt               ← Your email list (one per line)

config\
  email_config.json        ← Main settings (edit this first)
  smtp_config.json         ← SMTP server list
  mailgun_config.json      ← Mailgun API key
  sendinblue_config.json   ← Brevo/SendInBlue API key
  sendgrid_config.json     ← SendGrid API key
  postmark_config.json     ← Postmark server token
  gmail_admin_config.json  ← Gmail credentials
  office365_config.json    ← Office 365 credentials

elp\
  random_tags.txt          ← Lines for #RANDOMTAG
  random_phone.txt         ← Lines for #RANDOMPHONE
  random_locations.txt     ← Lines for #RANDOMLOCATION
  random_emailAdress.txt   ← Lines for #RANDOMEMAIL

attachment\                ← Put files here to attach
embedded-image\            ← Put x.png here for embedded emails
temp\                      ← Temp files (auto-managed)


TEMPLATE TAGS
─────────────
Use these in your subject line, fromName, or letter files:

  #EMAIL           → john@example.com
  #USER            → john
  #DOMAIN          → example.com
  #DOMs            → example
  #DOMC            → Example
  #BASE64EMAIL     → Base64 encoded email
  #DUALBASE64      → Double Base64 encoded email
  #RANDOMTAG       → Random line from elp\random_tags.txt
  #RANDOMPHONE     → Random line from elp\random_phone.txt
  #RANDOMLOCATION  → Random line from elp\random_locations.txt
  #RANDOMEMAIL     → Random line from elp\random_emailAdress.txt
  #ALPHA           → 1 random letter
  #ALPHA3          → 3 random letters
  #ALPHA5          → 5 random letters
  #NUM             → 1 random digit
  #NUM3            → 3 random digits
  #NUM5            → 5 random digits
  #MD5             → 32-char random hex (e.g. a3f9b2c1...)
  #TIMEZONE        → Current date/time in your timezone
  #DATE            → Current date
  #TIME            → Current time


LETTER TYPES (set in email_config.json → letterType)
──────────────────────────────────────────────────────
  0 = letter.txt           (plain text)
  1 = letter_html.html     (HTML — default)
  2 = embedded.html        (HTML + embedded image from embedded-image\x.png)
  3 = amp-template.html    (AMP email)
  4 = letter_html.html     (HTML + QR/barcode attachment)


PROVIDERS (set exactly ONE to 1 in email_config.json)
──────────────────────────────────────────────────────
  SMTP             → Your own SMTP server (supports multiple + rotation)
  mailGun          → Mailgun API
  sendInBlue       → Brevo/SendInBlue API
  sendGrid         → SendGrid SMTP
  postmark         → Postmark SMTP
  gmailAdmin       → Gmail (use App Password, not main password)
  office365Admin   → Office 365 SMTP


MULTI-SMTP ROTATION
────────────────────
Add multiple servers to smtp_config.json (as a JSON array).
Set smtpRotate in email_config.json to the number of emails per server:

  "smtpRotate": 100   → rotate every 100 emails


SPEED TIPS
──────────
- Set threads to 10–20 for maximum speed
- Set delaySec to 0 for no delay
- Use smtpRotate with multiple SMTPs to distribute load
- 500,000 emails with 10 threads ≈ 50,000–100,000 emails/hour


HELP
────
blastwave.exe --help
