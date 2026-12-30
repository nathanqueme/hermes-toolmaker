<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.png">
  <img src="assets/banner.png" alt="Hermes Toolmaker: your agent makes its own tools" width="100%">
</picture>

When Hermes has no tool for what you ask, it can make one from the API's own spec. The tools match it one to
one, down to every field. No LLM writes them, so the same spec always gives the same tools.

Powered by [Charter](https://github.com/nathanqueme/charter), an open-source library.

```bash
hermes plugins install nathanqueme/hermes-toolmaker --enable
```

Then say what you want, and which service to use:

> *send a new year postcard. make a tool for that using lob*

Hermes finds the spec, asks you first, and makes a tool for every action in the API. They work in the same
chat, and they stay on your machine as plain Python files. You own the code.

![Hermes finds Lob's spec, asks first, gets 104 tools in 1.2 seconds, then calls lob_postcard_create](assets/demo.gif)

*Sped up, on a test key: the postcard is an animation, nothing was mailed.*

To try it without a key, ask for something Lichess shows to everyone:

> *make tools for lichess and show me today's puzzle*

| API | Tools |
|---|---|
| [Lob](https://github.com/lob/lob-openapi), real postcards and letters | 104 |
| [Resend](https://github.com/resend/resend-openapi), email | 149 |
| [Lichess](https://github.com/lichess-org/api), chess | 191 |
| [Discord](https://github.com/discord/discord-api-spec) | 250 |

It reads OpenAPI, Swagger and Google discovery files. Most take a few seconds.

Your agent isn't handed all 250 at once: Hermes finds the one it needs with its own tool search.

## Why not ask Hermes to write one?

You can, and when an API has no machine-readable spec, that's the way to do it
([see here](https://docs.r28.ai/charter/start/coding-agents#the-skill)).
When it has one, there's nothing left to write: converting it takes seconds and gives you every action, with
the API's real field names and limits.

A wrong call is refused before it's sent, and your agent is told which field to fix. To add a rule of your
own, like a maximum amount, edit the file: it's checked on every call too.

## You stay in charge

- **Nothing is sent or changed without you.** Any call that creates, sends, edits or deletes shows you
  what it's about to do, and waits:

  ```text
  Lob: postcard create
  POST https://api.lob.com/v1/postcards

  to: Ana
  front: Happy New Year
  ```

  It stops asking if you choose Always for that action, or turn Hermes's approvals off. Reading never asks,
  even on an API that charges for it.

- **Keys stay out of the chat.** Save one in a terminal, and it works from your next message. It's kept in
  Hermes's own `.env`, the model never sees it, and it only ever goes to the API you saved it for:

  ```bash
  hermes toolmaker key lob
  ```

- **A description can't run code.** What is made from it is checked before use, and anything that is
  more than a plain list of fields is refused.
- **No scheduled surprises.** In a cron run, where nobody can approve, writes are blocked.

## What it does on your machine

- It downloads the spec from the link you approve, then calls that API. No telemetry, and no server of mine.
- What the API answers goes to the model you use, like any tool result.
- A short Python process makes the tools, then stops. The files stay in your Hermes folder.

## Commands

| Command | What it does |
|---|---|
| `hermes toolmaker list` | The APIs your agent has made tools for |
| `hermes toolmaker key <api>` | Saves an API's key. Add `--forget` to remove it |
| `hermes toolmaker remove <api>` | Removes an API's tools |

## Not yet

- APIs that need you to sign in (OAuth), like your own Gmail or Calendar. For Gmail, there is
  [Gmail Replies](https://github.com/nathanqueme/hermes-gmail-replies).
- APIs where every customer has their own address, like a Shopify store.
- Uploading files.
- GraphQL APIs.

Needs Hermes 1.1.0 or newer. Apache-2.0.
