"""Pull new movie releases from TMDB so the admin does not have to add every movie by hand.

Settings are read from review/.env (or real environment variables):
    TMDB_API_KEY      required. Either the v3 "API Key" or the v4 "Read Access Token".
    TMDB_REGION       default IN   (country whose release dates are used)
    TMDB_LANGUAGE     default hi   (original language of the movies; leave empty for all languages)
    TMDB_DAYS_BACK    default 45   (how far back to look for releases)
    TMDB_DAYS_AHEAD   default 30   (how far ahead to look for upcoming releases)
    TMDB_MAX_MOVIES   default 20   (most new movies added in one run)
    TMDB_AUTO_SYNC    default True (sync in the background when the home page is opened)
"""
import difflib
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta

import requests
from decouple import config
from django.core.files.base import ContentFile
from django.db import close_old_connections

from .models import Movie

log = logging.getLogger(__name__)

API = 'https://api.themoviedb.org/3'
IMAGE = 'https://image.tmdb.org/t/p/w500'
TIMEOUT = 12
AUTO_SYNC_EVERY_HOURS = 6


class TMDBError(Exception):
    """Carries a message that is safe to show (it never contains the API key)."""


def _settings():
    return {
        'key': config('TMDB_API_KEY', default='').strip(),
        'region': config('TMDB_REGION', default='IN').strip(),
        'language': config('TMDB_LANGUAGE', default='hi').strip(),
        'days_back': int(config('TMDB_DAYS_BACK', default=45)),
        'days_ahead': int(config('TMDB_DAYS_AHEAD', default=30)),
        'max_movies': int(config('TMDB_MAX_MOVIES', default=20)),
        'auto': config('TMDB_AUTO_SYNC', default=True, cast=bool),
    }


def _get(cfg, path, **params):
    headers = {}
    if len(cfg['key']) > 40:                      # v4 read access token
        headers['Authorization'] = 'Bearer ' + cfg['key']
    else:                                          # v3 api key
        params['api_key'] = cfg['key']
    try:
        r = requests.get(API + path, params=params, headers=headers, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else '?'
        if code == 401:
            raise TMDBError('TMDB rejected the API key. Check TMDB_API_KEY in review/.env.')
        raise TMDBError('TMDB returned error %s.' % code)
    except requests.RequestException:
        raise TMDBError('Could not reach TMDB. Check the internet connection.')
    except ValueError:
        raise TMDBError('TMDB sent an unreadable reply.')


def _norm(text):
    return re.sub(r'[^a-z0-9 ]', '', (text or '').lower()).strip()


def _year(value):
    value = value or ''
    return value[:4] if value[:4].isdigit() else None


def _same_movie(local_name, local_date, title, release):
    """True if a movie we already have is (very likely) this TMDB movie."""
    a, b = _norm(local_name), _norm(title)
    if not a or not b:
        return False
    ly, ry = _year(local_date), _year(release)
    if ly and ry and ly != ry:
        return False
    return a == b or a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def _find_local(title, release):
    for m in Movie.objects.filter(tmdb_id__isnull=True):
        if _same_movie(m.movi_name, m.rdate, title, release):
            return m
    return None


def _import_releases(cfg):
    today = date.today()
    params = {
        'region': cfg['region'],
        'with_release_type': '2|3',                       # theatrical releases
        'release_date.gte': (today - timedelta(days=cfg['days_back'])).isoformat(),
        'release_date.lte': (today + timedelta(days=cfg['days_ahead'])).isoformat(),
        'sort_by': 'primary_release_date.desc',
        'language': 'en-US',
    }
    if cfg['language']:
        params['with_original_language'] = cfg['language']

    result = {'added': 0, 'updated': 0, 'skipped': 0}
    for page in (1, 2):
        data = _get(cfg, '/discover/movie', page=page, **params)
        for item in data.get('results', []):
            if result['added'] >= cfg['max_movies']:
                return result
            try:
                _import_one(cfg, item, result)
            except TMDBError as e:
                log.warning('TMDB: skipped movie %s: %s', item.get('id'), e)
                result['skipped'] += 1
        if page >= data.get('total_pages', 1):
            break
    return result


def _import_one(cfg, item, result):
    tid = item['id']
    if Movie.objects.filter(tmdb_id=tid).exists():
        result['skipped'] += 1
        return

    detail = _get(cfg, '/movie/%s' % tid, append_to_response='credits', language='en-US')
    title = detail.get('title') or item.get('title') or ''
    release = detail.get('release_date') or item.get('release_date') or ''
    overview = (detail.get('overview') or '').strip()

    # The admin may already have added this movie by hand: link it instead of adding a copy.
    local = _find_local(title, release)
    if local:
        local.tmdb_id = tid
        if not local.description:
            local.description = overview
        local.save()
        result['updated'] += 1
        return

    poster = detail.get('poster_path') or ''
    if not title or not release or not poster.startswith('/'):
        result['skipped'] += 1                          # no poster or date: it would look broken
        return

    cast = (detail.get('credits') or {}).get('cast') or []
    actor = next((c['name'] for c in cast if c.get('gender') == 2), '')
    actress = next((c['name'] for c in cast if c.get('gender') == 1), '')

    try:
        img = requests.get(IMAGE + poster, timeout=TIMEOUT)
        img.raise_for_status()
    except requests.RequestException:
        raise TMDBError('poster download failed')

    movie = Movie(movi_name=title, hero_name=actor, heroin_name=actress,
                  rdate=release, description=overview, tmdb_id=tid)
    movie.image.save('tmdb_%s.jpg' % tid, ContentFile(img.content), save=False)
    movie.save()
    result['added'] += 1


def _fill_missing_stories(cfg):
    """Movies added by hand without a story: find them on TMDB and copy the story."""
    filled = 0
    for m in Movie.objects.filter(description='', tmdb_id__isnull=True)[:30]:
        params = {'query': m.movi_name, 'language': 'en-US'}
        if _year(m.rdate):
            params['primary_release_year'] = _year(m.rdate)
        try:
            found = _get(cfg, '/search/movie', **params).get('results', [])
        except TMDBError:
            continue
        for hit in found[:5]:
            if _same_movie(m.movi_name, m.rdate, hit.get('title'), hit.get('release_date')) \
                    and not Movie.objects.filter(tmdb_id=hit['id']).exists():
                m.tmdb_id = hit['id']
                m.description = (hit.get('overview') or '').strip()
                m.save()
                filled += 1
                break
    return filled


def run_sync():
    """Run one full sync. Returns {'added','updated','skipped'} or {'error': text}."""
    cfg = _settings()
    if not cfg['key']:
        return {'error': 'TMDB_API_KEY is missing in review/.env.'}
    try:
        result = _import_releases(cfg)
        result['updated'] += _fill_missing_stories(cfg)
    except TMDBError as e:
        return {'error': str(e)}
    return result


# ---------- background sync (so the home page never waits) ----------

_lock = threading.Lock()
STATE = {'running': False, 'started_at': 0.0, 'finished_at': None, 'result': None}


def _worker():
    try:
        result = run_sync()
    except Exception:
        log.exception('TMDB sync crashed')
        result = {'error': 'Sync stopped unexpectedly. See the server log.'}
    finally:
        close_old_connections()
    STATE.update(running=False, finished_at=datetime.now(), result=result)


def start_background_sync(force=False):
    """Start a sync in a background thread. Returns False if one is running or it ran recently."""
    with _lock:
        if STATE['running']:
            return False
        if not force and time.time() - STATE['started_at'] < AUTO_SYNC_EVERY_HOURS * 3600:
            return False
        STATE.update(running=True, started_at=time.time())
    threading.Thread(target=_worker, daemon=True).start()
    return True


def maybe_auto_sync():
    cfg = _settings()
    if cfg['key'] and cfg['auto']:
        start_background_sync()


def status():
    """What the admin dashboard shows."""
    r = STATE['result']
    if STATE['running']:
        text = 'A sync is running. Refresh this page in a minute.'
    elif r is None:
        text = 'Not synced since the server started. It runs on its own when someone opens the home page.'
    elif r.get('error'):
        text = 'Last sync failed: %s' % r['error']
    else:
        text = 'Last sync %s: %d new, %d updated, %d already there.' % (
            STATE['finished_at'].strftime('%d %b, %H:%M'), r['added'], r['updated'], r['skipped'])
    return {
        'configured': bool(_settings()['key']),
        'running': STATE['running'],
        'failed': bool(r and r.get('error')) and not STATE['running'],
        'text': text,
    }