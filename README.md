# helpdesk-ticket-create

[![tests](https://github.com/Brayanketchup/helpdesk-ticket-create/actions/workflows/tests.yml/badge.svg)](https://github.com/Brayanketchup/helpdesk-ticket-create/actions/workflows/tests.yml)

**Create a support ticket from the terminal, with a preview first and a read-back after.** It uses the helpdesk's own HTTP API, attaches files, and never writes to a database directly. One Python file, 3.10+, no packages.

I built the first version at work, where opening a ticket meant leaving the terminal to retype what was already in a text file. This is the generic public version: endpoints, field names and limits are all settings.

## Try it without a helpdesk

```bash
git clone https://github.com/Brayanketchup/helpdesk-ticket-create.git
cd helpdesk-ticket-create
python demo_server.py                 # in another terminal: a tiny in-memory helpdesk

export TICKET_CREATE_BASE_URL=http://127.0.0.1:8099      # PowerShell: $env:TICKET_CREATE_BASE_URL = "..."
python ticket_create.py --lists
python ticket_create.py --user-id 7 --user-name "Sam Lee" --dept IT --type 1 \
  --title "Export fails on large reports" --note "The export button returns an error over 10,000 rows."
```

That prints a preview. Add `--create` to send it:

```
Created: SUP-1001
Read back: note matches, 0 of 0 files on the ticket
```

## What it checks

- **Before sending:** title and note length, department and type against the lists the service returns, and each file's type and size. All problems are listed at once.
- **Repeats:** a ticket with the same title created from this PC in the last 24 hours stops the run, unless you pass `--again`.
- **After sending:** it reads the ticket back and compares the note and the number of files.
- **No answer:** if the connection drops after sending, it says the ticket *may* exist and exits with its own code, so a script doesn't blindly retry and create two.

| Exit code | Meaning |
|---|---|
| 0 | Created and verified, or a clean preview |
| 1 | The service refused it |
| 2 | The input is not ready |
| 3 | Created, but the read-back differs |
| 4 | No answer after sending: check before trying again |

## Setup for your helpdesk

Copy `config.example.json` to `config.json` (git-ignored) and change what differs.

| Setting | What it is |
|---|---|
| `base_url`, `token`, `headers` | Where the API is and how to sign in. `TICKET_CREATE_BASE_URL` and `TICKET_CREATE_TOKEN` override the file |
| `user_id`, `user_name` | Who creates the tickets |
| `limits` | Title and note length, file size and allowed file types |
| `endpoints` | Paths for the lists, the create call and the detail call |
| `fields` | The form field names your API expects |
| `response` | The key names in its JSON answers |

The create call is a `multipart/form-data` POST that answers JSON with the new ticket's id. Redirects are not followed, so the token never reaches another host.

It only creates tickets. It can't edit, reply to, close or delete one.

## Tests

```bash
python -m unittest discover tests
```

They run offline against the demo server, including a dropped connection and a lost attachment.

Related: [ai-ticket-agent](https://github.com/Brayanketchup/ai-ticket-agent) downloads and investigates tickets.

## License

MIT
