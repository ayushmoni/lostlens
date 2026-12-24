# Deploy LostLens (about 20 minutes, no installs)

Everything happens in your browser. You use **AWS CloudShell**, a terminal inside the AWS
Console that already has the AWS CLI and SAM CLI installed. You don't need to install
anything on your laptop.

**What you need:** an AWS account (Part A) and a phone to test with.

---

## Part A. AWS account (skip if you already have one)

1. Go to <https://aws.amazon.com/free/> and click **Create a free account**.
2. When asked, choose the **Free plan**. New accounts get Free Tier credits; this project
   uses a tiny fraction of them (see "Cost" at the bottom).
3. AWS will ask for a card and phone verification during sign-up. That's AWS's own
   identity check for every new account. LostLens itself never needs a card.
4. Sign in to the **AWS Console** as the root user (the email you signed up with).

## Part B. Pick the Mumbai region

In the top-right of the console, open the region menu and pick
**Asia Pacific (Mumbai) ap-south-1**. Rekognition, Lambda, API Gateway, DynamoDB, S3
and SNS all run there, and it's closest to you, so the app feels fast.

## Part C. Open CloudShell and get the project

1. Click the **CloudShell** icon (a `>_` box) in the console's top bar, or search
   "CloudShell". Wait ~30 seconds for the terminal to start.
2. In the terminal, run:

```bash
git clone https://github.com/ayushmoni/lostlens ~/lostlens && cd ~/lostlens
sam --version && aws sts get-caller-identity --query Account --output text
```

You should see a SAM version and your 12-digit account number.

## Part D. Deploy (about 3 minutes)

Replace the name with your college's short name:

```bash
bash scripts/deploy.sh "SRM KTR"
```

Optional: add an email that gets **every** alert (a lost-and-found desk, or you):

```bash
bash scripts/deploy.sh "SRM KTR" you@example.com
```

When it finishes you'll see:

```
============================================================
  LostLens is live:  https://abc123xyz.execute-api.ap-south-1.amazonaws.com/
============================================================
```

Open that URL on your phone.

If you passed an email, AWS sends a "Subscription Confirmation" email. Click
**Confirm subscription** or you won't get alerts.

## Part E. Test it (5 minutes)

1. On your phone, open the URL and tap **📷 Found**. Take a photo of a water bottle on a
   table. Pick where you "found" it, then **Post found item**.
   You should see the scanning animation, then Rekognition's labels with confidence bars.
2. Tap **🔎 Lost**. Type "Blue water bottle" (use the real colour), pick the same place and
   tap **Find my item**. The bottle should appear as a match with a score and reasons.
3. On the found item, tap **This is mine**, fill it in, and send. Then open
   **My posts → the found item**: the claim appears, and you can **Mark as returned**.
   The home page "reunited" counter goes up.

## Part F. Update after a change

Edit files in CloudShell (`nano src/static/styles.css`), then re-run
`bash scripts/deploy.sh "SRM KTR"`. Only the changed parts are updated.

## Part G. Remove it

```bash
cd ~/lostlens && bash scripts/destroy.sh
```

It asks you to type `DELETE`, empties the photo bucket and deletes the stack.

---

## If something goes wrong

| What you see | What to do |
|---|---|
| `sam: command not found` | Run `pip3 install --user aws-sam-cli`, then retry. (CloudShell normally has it.) |
| `Stack lostlens is in ROLLBACK_COMPLETE` | Run `sam delete --stack-name lostlens --region ap-south-1 --no-prompts`, then deploy again. |
| `AccessDenied` / `not authorized` | You're signed in as an IAM user without admin rights. Sign in as root, or give the user `AdministratorAccess`. |
| `SubscriptionRequiredException` for Rekognition | The account is still activating. Wait 10–30 minutes after sign-up and deploy again. |
| App opens but posting says "Something went wrong" | In the console open **CloudWatch → Log groups → /aws/lambda/lostlens-ApiFunction-…** and read the latest error. |
| Photo upload fails | Retry on better Wi-Fi; photos are shrunk to ~300 KB in the browser first. |
| No alert email | Check spam, and click the AWS confirmation link first. |

## Manual route (if you'd rather not use the script)

```bash
sam deploy --template-file template.yaml --stack-name lostlens --region ap-south-1 \
  --capabilities CAPABILITY_IAM --resolve-s3 --parameter-overrides CampusName="SRM KTR"
```

`sam deploy --guided` also works and walks you through each setting.

## Cost

Everything is sized for the Free Tier and new-account credits:

- **Rekognition:** each photo makes 3 calls (labels, text, safety check). The Free Tier
  covers 1,000 images a month per API for 12 months; beyond that it's roughly a tenth of
  a US cent per call. A demo with 50 photos costs nothing in practice.
- **Lambda, API Gateway, DynamoDB (5/5 provisioned), S3, SNS email:** all well inside
  their free allowances at campus-demo scale.
- Photos and posts auto-delete after 60 days (change `RetentionDays` in `template.yaml`).
- Optional safety net: in the console, **Billing → Budgets → Create budget → Zero spend
  budget** emails you if anything ever costs money.
