# Dispatcher 1.0 — integration guide (API v1)

Dispatcher is open to other programs and X-Plane plugins: ATC programs, virtual-airline clients and your own tools can
read the open flight, follow its progress and send the pilot messages. Everything stays on the pilot's computer.

## 1. Find Dispatcher

At every start Dispatcher writes `integration.json` into its data folder:

| System  | Data folder                       |
|---------|-----------------------------------|
| Windows | `%LOCALAPPDATA%\Dispatcher`       |
| Linux   | `~/.local/share/Dispatcher` (or `$XDG_DATA_HOME/Dispatcher`) |

```json
{"app": "Dispatcher", "version": "1.0.0", "apiVersion": 1, "port": 8797, "api": "http://127.0.0.1:8797/api/v1",
 "tokenFile": "<data folder>/integration.token", "pid": 1234, "started": 1797056531}
```

The API is at the address in `api`. Requests must use the host name `127.0.0.1` or `localhost`;
any other host name is refused.

## 2. Read (no key)

| Request | Answer |
|---|---|
| `GET /api/v1` | what the API offers, machine-readable |
| `GET /api/v1/status` | app, version, X-Plane and plugin connection, whether a flight is open |
| `GET /api/v1/flight` | `{"flight": null}` or the open release: `id, number, callsign, origin, destination, alternate, aircraft, aircraftName, passengers, filed, scheduledOut, phase, times {out, off, on, in}, stand` |
| `GET /api/v1/messages?since=<id>` | company messages after message `<id>` (all when left out), newest last, at most 100 |
| `GET /api/v1/events?since=<n>&wait=<s>` | events after number `<n>`; waits up to `<s>` seconds (at most 25) for the next one |
| `GET /api/v1/integrations` | state of the built-in SayIntentions.AI and VATSIM links |

Event types: `flight` (a release opened or closed; data is the flight or null), `phase`, `times`, `stand`
(`{flight, stand, airport}`) and `message`. Keep the last event number you received and pass it as `since`.
The last 500 events are kept.

## 3. Write (key needed)

```
POST /api/v1/message
Authorization: Bearer <contents of integration.token>
Content-Type: application/json

{"from": "MYTOOL", "text": "Gate change: 112"}
```

`from`: 1–24 letters, digits, space, `_ . -`. `text`: up to 400 characters. At most 6 messages a minute.
The message appears on the Dispatcher page, in the Dispatcher window inside X-Plane and in the event stream.
Answers: `200 {"ok": true}`, `400` bad input, `401` key missing or wrong, `429` too many, `409` not delivered.
`integration.token` can be read by the pilot's own user account only; do not copy it elsewhere.

## 4. Inside X-Plane (the Dispatcher plugin)

Read-only byte datarefs (text, not NUL-terminated: ask the size first with `XPLMGetDatab(ref, NULL, 0, 0)`):

`dispatcher/flight/number`, `dispatcher/flight/callsign`, `dispatcher/flight/origin`, `dispatcher/flight/destination`,
`dispatcher/flight/alternate`, `dispatcher/flight/aircraft`, `dispatcher/flight/stand`, `dispatcher/flight/phase`,
`dispatcher/message/text`, `dispatcher/message/header`

`dispatcher/connected` (int): 1 while the plugin is connected to Dispatcher.

`dispatcher/inbox` (byte, writable): write a whole message at offset 0 (up to 400 printable ASCII characters,
at most one a second) and it is delivered to the pilot as a message from `X-PLANE`.

Commands: `dispatcher/window`, `dispatcher/open`, `dispatcher/ask_weather`, `dispatcher/ask_stand`, `dispatcher/ask_next`.

## 5. Built-in links (Settings › Other programs; off until switched on)

- **SayIntentions.AI** — reads SayIntentions' local `flight.json`. With the pilot's own SayIntentions developer key it
  sends Dispatcher's stand to SayIntentions (SAPI `assignGate`) once per flight and stand. The key is stored encrypted
  (Windows: DPAPI; Linux: the system keyring when `secret-tool` is installed, else a file only the pilot's account can read).
- **VATSIM** — reads the public VATSIM data feed: whether the release's callsign is connected and which controllers are
  on at the origin and destination. Read only.

Other ATC programs (for example BeyondATC) use the channel above; Dispatcher adds a named link only for programs that
publish an interface for it.
