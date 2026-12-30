# Security

## Report a problem

Please do not describe a security problem in a public issue.

1. On GitHub, open the **Security** tab and press **Report a vulnerability**.
2. If that button is missing, open an issue that says only that you found a security problem, without any detail.
   You will get a private way to send the rest.

Say what you did, what happened, and which version you used (the dashboard shows it at the bottom left). Leave out real
tokens, keys and private posts.

One person maintains this project in their free time, so there is no promised answer time and no reward.

## Which versions get fixes

Only the newest version on `main`.

## What to know before you run it

- The dashboard has **no login**. Keep it on your own computer, or on a server where only you can reach it
  ([docs/deployment_guide.md](docs/deployment_guide.md)). Never put it on a public address.
- Tokens are stored on your machine: in `.env`, in `runtime/`, and in browser profiles. Whoever can read those files can post
  as you. Do not share them or a backup.
- If a token may have leaked, revoke it at the platform first, then connect again.

Especially interesting: a way to post without an approval, to read a token or a note from outside, to reach
the dashboard from another website, or to make an agent do more than read, draft and suggest.
