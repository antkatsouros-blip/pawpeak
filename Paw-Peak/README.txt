Paw Peak — server-backed development version
Requires Python 3.9+ (standard library only). Extract the ZIP, open a terminal in this folder.
Mac/Linux: PAW_OWNER_PASSWORD='your-new-strong-password' python3 server.py
Windows PowerShell: $env:PAW_OWNER_PASSWORD='your-new-strong-password'; python server.py
Open http://127.0.0.1:8000 in your browser. The owner password is configured on the server only. You can use your existing requested password for local testing, but change it before deployment. Never commit secrets.
Users sign up with email and a password of at least 12 characters. Guest browsing is supported. SQLite stores accounts, posts, chat and activity. Owner dashboard and moderation are authorized on the server. No prior browser data is imported.
Development only: email ownership verification, password reset, MFA, HTTPS hosting, production server, privacy policy/retention and payment/GPS integration remain necessary. Premium activation is a free demo. For HTTPS deployment set PAW_HTTPS=1 behind a correctly configured HTTPS reverse proxy; use a production-ready server and review rate limiting, storage and backups first. Do not expose this development server directly to the internet. Photos require internet access.
