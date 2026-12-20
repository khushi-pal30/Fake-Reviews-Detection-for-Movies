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
        'backlog_days_back': int(config('TMDB_BACKLOG_DAYS_BACK', default=1825)),   # ~5 years
        'backlog_max_movies': int(config('TMDB_BACKLOG_MAX_MOVIES', default=300)),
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


def _import_releases(cfg, days_back, days_ahead, max_movies, max_pages):
    today = date.today()
    params = {
        'region': cfg['region'],
        'with_release_type': '2|3',                       # theatrical releases
        'release_date.gte': (today - timedelta(days=days_back)).isoformat(),
        'release_date.lte': (today + timedelta(days=days_ahead)).isoformat(),
        'sort_by': 'primary_release_date.desc',
        'language': 'en-US',
    }
    if cfg['language']:
        params['with_original_language'] = cfg['language']

    result = {'added': 0, 'updated': 0, 'skipped': 0}
    for page in range(1, max_pages + 1):
        data = _get(cfg, '/discover/movie', page=page, **params)
        for item in data.get('results', []):
            if result['added'] >= max_movies:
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
    """Run one regular sync (new and upcoming releases only). Returns {'added','updated','skipped'} or {'error': text}."""
    cfg = _settings()
    if not cfg['key']:
        return {'error': 'TMDB_API_KEY is missing in review/.env.'}
    try:
        result = _import_releases(cfg, cfg['days_back'], cfg['days_ahead'], cfg['max_movies'], max_pages=2)
        result['updated'] += _fill_missing_stories(cfg)
    except TMDBError as e:
        return {'error': str(e)}
    return result


def run_backlog_sync():
    """One-off, bigger pull covering many past years, for loading the whole catalogue at once."""
    cfg = _settings()
    if not cfg['key']:
        return {'error': 'TMDB_API_KEY is missing in review/.env.'}
    try:
        result = _import_releases(cfg, cfg['backlog_days_back'], 0, cfg['backlog_max_movies'], max_pages=30)
        result['updated'] += _fill_missing_stories(cfg)
    except TMDBError as e:
        return {'error': str(e)}
    return result


# ---------- background sync (so the admin never has to wait on the page) ----------

def _make_runner(run_fn, label):
    """Builds the (lock, state, start, status) quartet for one kind of sync, with no copy-paste bugs between them."""
    lock = threading.Lock()
    state = {'running': False, 'started_at': 0.0, 'finished_at': None, 'result': None}

    def worker():
        try:
            result = run_fn()
        except Exception:
            log.exception('TMDB %s crashed', label)
            result = {'error': 'Sync stopped unexpectedly. See the server log.'}
        finally:
            close_old_connections()
        state.update(running=False, finished_at=datetime.now(), result=result)

    def start(force=False, min_gap_seconds=0):
        with lock:
            if state['running']:
                return False
            if not force and time.time() - state['started_at'] < min_gap_seconds:
                return False
            state.update(running=True, started_at=time.time())
        threading.Thread(target=worker, daemon=True).start()
        return True

    def get_status(idle_text, running_text):
        r = state['result']
        if state['running']:
            text = running_text
        elif r is None:
            text = idle_text
        elif r.get('error'):
            text = 'Last %s failed: %s' % (label, r['error'])
        else:
            text = 'Last %s %s: %d new, %d updated, %d already there.' % (
                label, state['finished_at'].strftime('%d %b, %H:%M'), r['added'], r['updated'], r['skipped'])
        return {'running': state['running'], 'failed': bool(r and r.get('error')) and not state['running'], 'text': text}

    return state, start, get_status


_quick_state, _start_quick, _quick_status = _make_runner(run_sync, 'sync')
_backlog_state, _start_backlog, _backlog_status = _make_runner(run_backlog_sync, 'import')

# kept for backward compatibility with anything that read the old name directly
STATE = _quick_state


def start_background_sync(force=False):
    """Start the small, regular sync (new and upcoming releases). Skips if one ran recently, unless force=True."""
    return _start_quick(force=force, min_gap_seconds=AUTO_SYNC_EVERY_HOURS * 3600)


def start_backlog_sync(force=False):
    """Start the one-off big import covering many past years. Meant to be triggered by hand, once."""
    return _start_backlog(force=force)


def maybe_auto_sync():
    cfg = _settings()
    if cfg['key'] and cfg['auto']:
        start_background_sync()


def status():
    """What the admin dashboard shows for the regular sync."""
    out = _quick_status(
        idle_text='Not synced since the server started. It runs on its own when someone opens the home page.',
        running_text='A sync is running. Refresh this page in a minute.')
    out['configured'] = bool(_settings()['key'])
    return out


def backlog_status():
    """What the admin dashboard shows for the one-off backlog import."""
    out = _backlog_status(
        idle_text='Not run yet. This pulls movies from the past few years in one go, so you do not have to add old movies by hand.',
        running_text='Importing older movies. This can take a few minutes for a few years of movies; refresh this page to check.')
    out['configured'] = bool(_settings()['key'])
    return out