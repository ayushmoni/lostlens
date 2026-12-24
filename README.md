# LostLens

A lost-and-found web app for a campus. You photograph what you found, Amazon Rekognition works out what it is, and the app matches it with what people have reported missing.

Won the **AWS ShipIt Challenge** at Techfest, IIT Bombay (November 2026), as one of 50 winning projects.

![Four screens: a found bottle, the labels Rekognition gave it, a 66% match with reasons, and the claim form](docs/screens.png)

*A found bottle is posted, tagged, matched to a lost report with reasons, and claimed with proof.*

**[Play with the idea in your browser](https://ayushmoni.in/#lostlens)**

## The problem

Lost things on a campus end up in a WhatsApp group, a box at the gate or someone's bag. Owners don't know where to look, and a post like "found a bottle near the library" rarely reaches the right person.

## How it works

1. **Photo.** The finder takes one picture. The browser shrinks it and guesses the colour.
2. **Tags.** Rekognition blocks unsafe photos, labels the object and reads any text on it.
3. **Match.** The owner describes what they lost in their own words. Each found item gets a score out of 100, with reasons such as "Same colour: blue".
4. **Claim.** The owner must describe something only they would know. Only the person who posted the item sees claims and contact details.
5. **Alert.** People who leave an email address hear about strong matches and claims.

## How matching is scored

| Signal | Points | Example |
|--------|--------|---------|
| Type of object | up to 55 | "Water Bottle" and "Milton flask" both count as a bottle |
| Text on the item | up to 25 | A name on an ID card matches a word the owner typed |
| Colour | -10 to +10 | "navy" and "blue" count as the same |
| Place | +10 | Both say "Library" |
| Dates | -20 | Found more than two days before it was lost |

Matches show from 30 points, and emails go out from 60.

## Built with

| Service | Job |
|---------|-----|
| Amazon Rekognition | Labels, text on the item, unsafe-photo check |
| AWS Lambda (Python) | Web app, API and matching |
| Amazon API Gateway | Public address and rate limits |
| Amazon S3 | Private photo storage |
| Amazon SNS | Email alerts |
| AWS SAM | Sets up everything, including the database, from one template |

The front end is plain HTML, CSS and JavaScript with no build step.

## Privacy

- Names and roll numbers read from photos are used for matching and never sent to other users.
- There are no accounts. Each post has a secret token kept on the poster's phone, and the server stores only its hash.
- Photos and posts are deleted automatically after 60 days.

## Run the tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The 13 tests use a pretend AWS, so they need no account. They cover the matching and the full path from found to returned.

## Deploy your own

See [DEPLOY.md](DEPLOY.md). It takes one command in AWS CloudShell. AWS may charge for heavy use.

## Code map

| File | Job |
|------|-----|
| `src/app.py` | API, Rekognition, uploads, alerts |
| `src/matching.py` | Matching and scoring |
| `src/static/` | The web app |
| `template.yaml` | AWS setup |
| `tests/` | Automated tests |

## Limits

- Matching depends on what Rekognition recognises, so unusual items can be missed.
- Anyone with the link can post, because there is no college sign-in yet.
- It compares labels and words, not the pictures themselves.

## Made with AI

The code in this project was written with AI coding tools.

---

By [Ayush Moni](https://ayushmoni.in), AI & ML student at SRM Institute of Science and Technology.
