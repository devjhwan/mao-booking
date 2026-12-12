# mao-booking

A resource booking server.

## Running

```
pip install -r requirements.txt
BOOKING_ADMIN_TOKEN=secret python -m booking
```

| Variable | Meaning |
| --- | --- |
| `BOOKING_ADMIN_TOKEN` | Required. Admin requests send `Authorization: Bearer <token>`. |
| `BOOKING_PORT` | Port on 127.0.0.1, default 8000. |
| `BOOKING_DB_PATH` | SQLite file, default `data/booking.db`. |
| `BOOKING_TEST_CLOCK` | `1` enables `PUT /test/clock` and `POST /test/reset` (admin only). |
| `BOOKING_DEMO` | `1` turns on demo mode (below). Any other value or none: off. |

Run the tests with `bash test.sh`.

## Demo mode

For the public portfolio demo. With `BOOKING_DEMO=1`:

- **Demo data.** On start, all stored data is replaced with the demo data:
  - Settings: time zone America/Chicago, open Monday-Friday 08:00-18:00, closed on weekends and on
    holidays, no booking window.
  - Holidays: the US federal holidays of the current and the next year, on their observed dates (a holiday on a
    Saturday is observed the Friday before, on a Sunday the Monday after).
  - Resources `room-a` (Room A), `room-b` (Room B), `focus-booth` (Focus Booth) and `board-room` (Board Room).
    Board Room has a closure on the afternoon (12:00-18:00) of the first open Friday (not a holiday) after the
    reset day, so it differs from the shared settings.
  - Bookings by the user `demo-carol`: on the first open day after the reset day Board Room 09:00-10:00,
    Room A 10:00-11:00 and Room B 13:00-14:30; on the second open day Focus Booth 09:00-10:00.
  - The log holds the entries written while creating this data.
- **Reset.** `POST /demo/reset` restores the demo data for the day it is called. It needs no admin token
  (rate limits belong in front of the server) and returns `200 {}`. The server also resets itself every day at
  04:00 America/Chicago; it checks every 30 seconds, and a reset time that passes while the server is down is
  skipped. Without demo mode `POST /demo/reset` is 404.
- **Limits.**
  - At most 50 resources and 2,000 bookings: creating more is `409` with a `detail` message.
  - At most 20,000 log entries: writing more deletes the oldest-written entries.
  - Every input string is at most 40 characters: JSON body strings and object keys, query parameters and the
    `X-User-Id` header. A longer one is `400` and nothing changes.
