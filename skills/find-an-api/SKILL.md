---
name: find-an-api
description: Choose a service for a job no tool can do, and find the description file (OpenAPI, Swagger or Google discovery) of its API, so toolmaker_make can turn it into tools.
---

# Find an API's description file

`toolmaker_make` needs the file itself, a `.json` or `.yaml` that starts with `openapi:`, `swagger:` or
`"kind": "discovery#restDescription"`. Stop at the first hit.

**No service named?** ("then make one", "find a tool for that".) Choose it yourself: a well-known service whose
API does exactly this job and that publishes its own description file, best one with a free or test key. Say
which one you chose and why, in one sentence, then make the tools. The user still approves.

1. **Google** (`*.googleapis.com`): fetch `https://www.googleapis.com/discovery/v1/apis?name=<api>` and use the
   `discoveryRestUrl` of the preferred version.
2. **The docs site**: `/llms.txt` often links it. Else try `/openapi.json`, `/openapi.yaml`,
   `/api-reference/openapi.json`, `/swagger.json` and `/v3/api-docs` on the docs host, then on the API host.
3. **The company's GitHub**, where most are: search the web for `<service> openapi github`, look in the
   organisation's own repositories (`openapi`, `api-spec`, `rest-api-description`), and use the
   `raw.githubusercontent.com` link. Prefer a bundled file over one split into many.
4. None of these: tell the user this API publishes no description file. Do not write one yourself, and do not
   use a copy made by somebody else.

Use only the company's own file. Check its title and server address name the service the user asked for: the
calls, and any key the user saves, go to that address.
