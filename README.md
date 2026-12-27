# Hermes Toolmaker

Your agent makes its own tools.

Ask for something Hermes has no tool for. It finds the service's API description, makes a tool for
every action in it, and uses them in the same chat. They're still there tomorrow.

```bash
hermes plugins install nathanqueme/hermes-toolmaker --enable
```

Then try:

> *Make tools from https://raw.githubusercontent.com/lob/lob-openapi/main/dist/lob-api-bundled.yml
> and print a postcard for Ana that says happy new year.*

| API | Tools |
|---|---|
| [Lob](https://github.com/lob/lob-openapi), real postcards and letters | 104 |
| [Resend](https://github.com/resend/resend-openapi), email | 149 |
| [Lichess](https://github.com/lichess-org/api), chess | 191 |
| [Discord](https://github.com/discord/discord-api-spec) | 250 |

It reads OpenAPI, Swagger and Google discovery files. Most take a few seconds.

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

## How it works

The tools are written by [Charter](https://github.com/nathanqueme/charter), an open-source library that
turns an API's description into typed tools. No AI writes them, so the same description always gives the
same tools.

Needs Hermes 1.1.0 or newer. Apache-2.0.
