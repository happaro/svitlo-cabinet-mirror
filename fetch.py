#!/usr/bin/env python3
"""Reads one household's outage schedule from the e-svitlo cabinet
(vn.e-svitlo.com.ua) and keeps it as a small JSON file.

The login and password come from the environment (ESVITLO_LOGIN,
ESVITLO_PASSWORD) and are never printed, and neither is the session cookie.
A Cloudflare check is never worked around: the script stops and says so.

Exit codes: 0 the file is up to date, 75 the site did not answer (try again
later), 1 anything that needs a person (wrong login, a browser check, an
answer without a schedule).
"""

import http.client
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = os.environ.get("ESVITLO_BASE", "https://vn.e-svitlo.com.ua").rstrip("/")
LOGIN_PATH = "/registr_all_user/login_all_user"
ACCOUNTS_PATH = "/account_household"
SCHEDULE_PATH = "/ip_cabinet/restfull_api/improvise/api_main/get_user_disconnections_image_api.json"
USER_AGENT = "svitlo-cabinet-mirror/1 (+https://github.com/happaro/svitlo-cabinet-mirror)"

# The site can take over half a minute to send the first byte.
TIMEOUT = 90
RETRY_PAUSE = 5
# An unchanged schedule is written again this often, as a sign of life.
HEARTBEAT = 3600
SILENT_EXIT = 75


class Blocked(Exception):
    """The site answered with a Cloudflare browser check."""


class Silent(Exception):
    """The site did not answer, twice."""


class Refused(Exception):
    """The site answered, but not with a schedule."""


def is_challenge(text):
    head = text[:20000]
    return "Just a moment" in head or "cf-chl" in head or "challenge-platform/h/" in head


def call(opener, path, fields=None, accept=None):
    """One request with one retry. Returns the body as text."""
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "uk"}
    if accept:
        headers["Accept"] = accept
    data = None
    if fields is not None:
        data = urllib.parse.urlencode(fields).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = BASE
    problem = ""
    for attempt in (1, 2):
        request = urllib.request.Request(BASE + path, data=data, headers=headers)
        try:
            with opener.open(request, timeout=TIMEOUT) as response:
                text = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            if is_challenge(error.read().decode("utf-8", "replace")):
                raise Blocked() from None
            problem = "HTTP %d" % error.code
        except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
            # Only the kind of failure: never the request or its headers.
            problem = type(getattr(error, "reason", error)).__name__
        else:
            if is_challenge(text):
                raise Blocked()
            return text
        if attempt == 1:
            time.sleep(RETRY_PAUSE)
    raise Silent("%s: %s" % (path, problem))


def read_cabinet(login, password):
    """Signs in and returns the cabinet's raw schedule answer (a dict)."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    call(opener, LOGIN_PATH, {"email": login, "password": password})
    accounts = call(opener, ACCOUNTS_PATH)
    if 'name="password"' in accounts:
        raise Refused("wrong login or password")
    found = re.search(r"account_household/[a-z_]+\?a=(\d+)", accounts)
    if not found:
        raise Refused("the cabinet has no household account")

    body = call(opener, SCHEDULE_PATH, {"mobile_v": "true", "a": found.group(1)}, accept="application/json")
    try:
        answer = json.loads(body)
    except ValueError:
        raise Refused("the schedule answer is not JSON") from None
    if not isinstance(answer, dict):
        raise Refused("the schedule answer is not an object")
    return answer


def day(payload, with_tomorrow):
    """The fields the apps read, in the cabinet's own names."""
    kept = {
        "cherga_n": payload.get("cherga_n"),
        "date_today": payload.get("date_today"),
        "no_data": payload.get("no_data"),
        "lst_time_disc": [
            {"start_time": item.get("start_time"), "end_time": item.get("end_time")}
            for item in payload.get("lst_time_disc") or []
            if isinstance(item, dict)
        ],
    }
    tomorrow = payload.get("dict_tom")
    if with_tomorrow and isinstance(tomorrow, dict) and tomorrow:
        kept["dict_tom"] = day(tomorrow, with_tomorrow=False)
    return kept


# Fields whose values say what the cabinet means; everything else is shown
# by name and type only, so the public log never carries an address or a name.
TELLING = {"cherga_n", "no_data", "date_today", "err", "error", "message", "msg", "status", "text", "info", "notice", "text_show", "text_dod", "filia_name", "last_update"}


def shape(value, key=None, depth=0):
    """The answer's structure, for the log when it holds no schedule."""
    if isinstance(value, dict):
        if depth > 3:
            return "{...}"
        return "{" + ", ".join("%s: %s" % (k, shape(v, k, depth + 1)) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[%d x %s]" % (len(value), shape(value[0], key, depth + 1) if value else "-")
    if key in TELLING and (value is None or isinstance(value, (bool, int, float)) or len(str(value)) <= 1500):
        return json.dumps(value, ensure_ascii=False)
    return type(value).__name__


def is_queue(value):
    return isinstance(value, str) and re.fullmatch(r"\d{1,2}\.\d{1,2}", value) is not None


def published(answer, known_queue=None):
    """The file's content without its time stamp. `known_queue` is the
    account's queue from the last file, for an answer that names none."""
    today = answer.get("data")
    queue = today.get("cherga_n") if isinstance(today, dict) else None
    if is_queue(queue):
        return {"queue": queue, "data": day(today, with_tomorrow=True)}
    # An address VOE has put on emergency outages has no queue: the answer
    # keeps its day, but the list of the address's queues is empty. The
    # queue's schedule does not hold there; the apps say so.
    if isinstance(today, dict) and today.get("gpv_queue_list") == [] and today.get("date_today"):
        return {
            "queue": known_queue,
            "data": {"date_today": today.get("date_today"), "no_data": True, "gpv_queue_list": []},
        }
    raise Refused("the cabinet gave no schedule: " + shape(answer))


def last_queue(path):
    """The queue the last file names, if any."""
    try:
        with open(path, encoding="utf-8") as file:
            old = json.load(file)
    except (OSError, ValueError):
        return None
    if not isinstance(old, dict):
        return None
    queue = old.get("queue")
    if not is_queue(queue) and isinstance(old.get("data"), dict):
        queue = old["data"].get("cherga_n")
    return queue if is_queue(queue) else None


def is_due(path, content, now):
    """True when the file must be written: new content, or an old stamp."""
    try:
        with open(path, encoding="utf-8") as file:
            old = json.load(file)
        stamp = datetime.strptime(old.pop("fetchedAt"), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return True
    return old != content or (now - stamp).total_seconds() >= HEARTBEAT


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "data/cabinet.json"
    login = os.environ.get("ESVITLO_LOGIN", "")
    password = os.environ.get("ESVITLO_PASSWORD", "")
    if not login or not password:
        return fail("set ESVITLO_LOGIN and ESVITLO_PASSWORD in the environment")

    try:
        content = published(read_cabinet(login, password), known_queue=last_queue(path))
    except Blocked:
        return fail("e-svitlo asks for a Cloudflare browser check; it is not worked around")
    except Refused as error:
        return fail(str(error))
    except Silent as error:
        print("e-svitlo did not answer (%s)" % error, file=sys.stderr)
        return SILENT_EXIT

    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = content["data"]
    if "cherga_n" in today:
        summary = "queue %s, %s: %d outages" % (today["cherga_n"], today["date_today"], len(today["lst_time_disc"]))
    else:
        summary = "queue %s, %s: no queue at this address (emergency outages)" % (content["queue"], today["date_today"])
    if not is_due(path, content, now):
        print("unchanged (%s)" % summary)
        return 0
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump({"fetchedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"), **content}, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print("written (%s)" % summary)
    return 0


def fail(message):
    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "error: "
    print(prefix + message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
