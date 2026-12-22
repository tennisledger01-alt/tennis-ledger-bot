#!/usr/bin/env python3
"""
ONE-TIME setup. Run this locally, logged into (in your browser) the X account
you want the bot to post from (e.g. @TennisLedger).

It walks the OAuth 2.0 Authorization Code + PKCE flow and saves tokens.json,
which contains the refresh token the bot needs to post indefinitely.

    pip install -r requirements.txt
    export X_CLIENT_ID=...        # from the portal
    export X_CLIENT_SECRET=...    # from the portal
    python authorize.py
"""
import os
import json
import time
import sys

# The callback is http://localhost (not https), which is fine for a local
# one-time authorization. Allow oauthlib to accept it.
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

import tweepy

CLIENT_ID = os.environ["X_CLIENT_ID"]
CLIENT_SECRET = os.environ["X_CLIENT_SECRET"]
REDIRECT_URI = os.environ.get("X_REDIRECT_URI", "http://localhost:8080/callback")
SCOPES = ["tweet.read", "tweet.write", "users.read", "offline.access"]

handler = tweepy.OAuth2UserHandler(
    client_id=CLIENT_ID,
    client_secret=CLIENT_SECRET,     # confidential client
    redirect_uri=REDIRECT_URI,
    scope=SCOPES,
)

print("\n1) Open this URL in the browser where you're logged in as the bot account:\n")
print("   " + handler.get_authorization_url() + "\n")
print("2) Approve. Your browser will try to open "
      f"{REDIRECT_URI} and show a 'can't connect' page -- that's fine.")
print("3) Copy the FULL address from the browser's address bar and paste it below.\n")

resp = input("Paste the full redirected URL here: ").strip()
token = handler.fetch_token(resp)

data = {
    "access_token": token["access_token"],
    "refresh_token": token["refresh_token"],
    "expires_at": token.get("expires_at", time.time() + token.get("expires_in", 7200)),
}
with open("tokens.json", "w") as f:
    json.dump(data, f, indent=2)

print("\nSaved tokens.json. Keep it private -- it can post as your account.")
print("You can now run:  python post_to_x.py")
