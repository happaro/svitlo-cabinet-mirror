# svitlo-cabinet-mirror

A scheduled copy of one household's power-outage schedule from the Vinnytsia
e-svitlo cabinet (`vn.e-svitlo.com.ua`), for the «Світло» apps
([svitlo-bar](https://github.com/happaro/svitlo-bar)).

The cabinet follows the operator (VOE) within minutes but is often very slow:
half a minute per request, three requests to sign in. A phone widget cannot
wait that long. So a GitHub Actions job signs in every ten minutes and keeps
the answer here, where every device reads it with one fast request:

```
https://raw.githubusercontent.com/happaro/svitlo-cabinet-mirror/main/data/cabinet.json
```

## The file

```json
{
  "fetchedAt": "2026-11-30T12:03:41Z",
  "queue": "4.2",
  "data": {
    "cherga_n": "4.2",
    "date_today": "30.11.2026",
    "no_data": false,
    "lst_time_disc": [{"start_time": "18:00", "end_time": "19:30"}],
    "dict_tom": {"cherga_n": "4.2", "date_today": "01.12.2026", "no_data": true, "lst_time_disc": []}
  }
}
```

`data` keeps the cabinet's own field names: the queue (`cherga_n`), the day
(`date_today`, Europe/Kyiv), the outage ranges, and tomorrow as `dict_tom`.
A day with `no_data` is not published yet. `fetchedAt` is UTC. `queue` is the
account's queue as the cabinet last named it.

When VOE puts the address on emergency outages («графіки погодинного
відключення не діють… застосувати за Вашою адресою графіки аварійного
відключення»), the cabinet names no queue for it: `gpv_queue_list` is empty
and `cherga_n` is gone. The file then says so, and `queue` keeps the last
queue it named, so the apps know whose hours no longer hold:

```json
{
  "fetchedAt": "2026-12-18T13:00:00Z",
  "queue": "4.2",
  "data": {"date_today": "18.12.2026", "no_data": true, "gpv_queue_list": []}
}
```

It holds one queue only: the cabinet shows nothing but the signed-in
account's own queue. The file is committed when the schedule changes, and
once an hour otherwise as a sign of life.

## Setup

Add two repository secrets (Settings › Secrets and variables › Actions):
`ESVITLO_LOGIN` and `ESVITLO_PASSWORD`. Nothing else is stored anywhere, and
the script never prints them or the session cookie.

To try it locally, type the login and the password at the prompts (they stay
out of the shell history), then run the script:

```bash
read -r "ESVITLO_LOGIN?login: " && read -rs "ESVITLO_PASSWORD?password: " && export ESVITLO_LOGIN ESVITLO_PASSWORD
```

```bash
python3 fetch.py data/cabinet.json
```

## Failures

- The site did not answer (it is often down for hours): the run passes with a
  warning and the last copy stays.
- A wrong login, an answer the script does not know, or a Cloudflare browser
  check: the run fails and says which, with the answer's field names and
  types (never an address or a name) in the log. A browser check is never
  worked around.
