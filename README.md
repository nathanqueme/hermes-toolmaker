<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.png">
  <img src="assets/banner.png" alt="Hermes Toolmaker: your agent makes its own tools" width="100%">
</picture>

# Hermes Toolmaker

Your agent makes its own tools, and you own the code.

They're converted straight from an API's OpenAPI spec, in seconds. No LLM writes them, so the same spec
always gives the same tools. Powered by [Charter](https://github.com/nathanqueme/charter), an open-source library.

Ask for something Hermes has no tool for. It finds the API's spec, makes a tool for every action in it,
and uses them in the same chat. They're plain Python files on your machine, so they're still there tomorrow.

```bash
hermes plugins install nathanqueme/hermes-toolmaker --enable
```

Then try:

> *send a new year postcard. make a tool for that using lob*

| API | Tools |
|---|---|
| [Lob](https://github.com/lob/lob-openapi), real postcards and letters | 104 |
| [Resend](https://github.com/resend/resend-openapi), email | 149 |
| [Lichess](https://github.com/lichess-org/api), chess | 191 |
| [Discord](https://github.com/discord/discord-api-spec) | 250 |

It reads OpenAPI, Swagger and Google discovery files. Most take a few seconds.

## Why not ask Hermes to write one?

You can, and when an API has no machine-readable spec, that's the way to do it
([see here](https://docs.r28.ai/charter/start/coding-agents#the-skill)).
When it has one, there's nothing left to write: converting it takes seconds and gives you every action, with
the API's real field names and limits.

A wrong call is refused before it's sent, and your agent is told which field to fix. To add a rule of your
own, like a maximum amount, edit the file: it's checked on every call too.

## You stay in charge

- **Nothing is sent or changed without you.** Reading is free. Any call that creates, sends, edits or
  deletes shows you what it's about to do, and waits:

  ```text
  Lob: postcard create
  POST https://api.lob.com/v1/postcards

  to: Ana
  front: Happy New Year
  ```

- **Keys stay out of the chat.** Save one in a terminal. It's kept in Hermes's own `.env`, the model
  never sees it, and it only ever goes to the API you saved it for:

  ```bash
  hermes toolmaker key lob
  ```

- **A description can't run code.** What is made from it is checked before use, and anything that is
  more than a plain list of fields is refused.
- **No scheduled surprises.** In a cron run, where nobody can approve, writes are blocked.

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

Needs Hermes 1.1.0 or newer. Apache-2.0.
