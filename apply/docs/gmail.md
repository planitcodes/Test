# Connecting Gmail

Optional. With it, APPLY reads verification emails when it creates an account, and notices confirmations, interview invitations and rejections. It asks for one permission, `gmail.readonly`, which lets it read all mail but not send, change or delete any. It stores classified results, never message text or codes.

## 1. Create an OAuth client

Google renames these pages from time to time.

1. Open [console.cloud.google.com](https://console.cloud.google.com) and create a project.
2. Under **APIs & Services > Library**, enable **Gmail API**.
3. Set up the **OAuth consent screen** (also called Google Auth Platform) as an **External** app. Your own email address is enough for the contacts.
4. Under **Data access**, add the scope `https://www.googleapis.com/auth/gmail.readonly`.
5. Under **Audience**, choose **Publish app**. If it stays in *Testing*, Google ends the connection after 7 days. You do not need to submit it for verification for personal use.
6. Under **Clients**, create a client of type **Desktop app**. Copy the client ID and secret.

## 2. Connect

In APPLY, open **Settings > Gmail**:

1. Save the client ID and secret.
2. Choose **Get the sign-in link**, then **Continue to Google**. Google warns that the app is not verified, because it is your own. Choose Advanced, then continue.
3. Your browser ends on an address that starts with `http://127.0.0.1:8085/gmail/callback`. When APPLY runs on another machine this page does not load, which is expected. Copy the whole address, paste it into step 3 in APPLY and choose **Connect**.

Do this right away: the code in the address is valid for only a few minutes.

To disconnect, use the same page. You can also remove access at [myaccount.google.com/permissions](https://myaccount.google.com/permissions).
