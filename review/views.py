from django.shortcuts import render,redirect
from django.contrib.auth.models import User,auth
from django.contrib.auth import authenticate,login
from .models import *
import joblib 
from datetime import date, datetime
from functools import wraps
from django.http import Http404, JsonResponse
from django.urls import reverse
from . import tmdb
import os
import logging

log = logging.getLogger(__name__)

# --- Fake-review ML model: load once when the server starts, not on every request ---
_ML_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    _vectorizer = joblib.load(os.path.join(_ML_DIR, 'vectorizer.pkl'))
    _fake_model = joblib.load(os.path.join(_ML_DIR, 'fake_review_model.pkl'))
except Exception:
    log.exception('Could not load the fake-review ML model; falling back to the keyword check.')
    _vectorizer = None
    _fake_model = None

def classify_review(text):
    """
    Runs a review's text through the trained ML model.
    Returns (label, confidence) where label is 'Real' or 'Fake' and confidence is 0-100
    (how sure the model is about that label). Returns (None, None) if the model files
    aren't there, so callers can fall back to something simpler.
    """
    if not _vectorizer or not _fake_model or not text or not text.strip():
        return None, None
    vec = _vectorizer.transform([text])
    pred = _fake_model.predict(vec)[0]                 # 1 = Real, 0 = Fake (matches training)
    proba = _fake_model.predict_proba(vec)[0][pred]
    label = 'Real' if pred == 1 else 'Fake'
    return label, round(float(proba) * 100, 1)

# Create your views here.

def staff_only(view):
    """Only a logged-in admin (staff user) may open the page; everyone else goes to the login page."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not (request.user.is_authenticated and request.user.is_staff):
            return redirect('login_page')
        return view(request, *args, **kwargs)
    return wrapper

def build_movie_cards():
    """Every movie with its average star rating and review count, newest release first."""
    totals = {}
    for r in Review.objects.all():
        try:
            stars = int(r.star)
        except (TypeError, ValueError):
            continue
        t = totals.setdefault(str(r.rid), [0, 0])
        t[0] += stars
        t[1] += 1

    cards = []
    today = date.today()
    for m in Movie.objects.all():
        total, count = totals.get(str(m.id), (0, 0))
        try:
            release = datetime.strptime(m.rdate, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            release = None
        avg = round(total / count, 1) if count else None
        cards.append({
            'movie': m,
            'release': release,
            'avg': avg,
            'stars_pct': int(avg * 20) if avg else 0,
            'count': count,
            'upcoming': bool(release and release > today),
        })
    # Newest release first. To order by "most recently added" instead, sort by c['movie'].id only.
    cards.sort(key=lambda c: (c['release'] or date.min, c['movie'].id), reverse=True)
    return cards

def _matching_cards(q):
    """Movie cards whose name, actor or actress contains q (case-insensitive)."""
    if not q:
        return []
    ql = q.lower()
    matches = []
    for c in build_movie_cards():
        m = c['movie']
        haystack = ' '.join([m.movi_name or '', m.hero_name or '', m.heroin_name or '']).lower()
        if ql in haystack:
            matches.append(c)
    return matches

def search_movies(request):
    q = request.GET.get('q', '').strip()
    return render(request, 'search_movies.html', {'query': q, 'cards': _matching_cards(q)})

def search_suggest(request):
    q = request.GET.get('q', '').strip()
    cards = _matching_cards(q)[:6]
    data = [{
        'url': reverse('movie_detail', args=[c['movie'].id]),
        'name': c['movie'].movi_name,
        'cast': ', '.join(filter(None, [c['movie'].hero_name, c['movie'].heroin_name])),
        'image': c['movie'].image.url if c['movie'].image else '',
        'upcoming': c['upcoming'],
        'release': c['release'].strftime('%d %b %Y') if c['release'] else c['movie'].rdate,
    } for c in cards]
    return JsonResponse({'results': data})

def release_calendar(request):
    """Upcoming movies grouped by release date, soonest first."""
    upcoming = sorted((c for c in build_movie_cards() if c['upcoming']), key=lambda c: c['release'] or date.max)
    groups = []
    for c in upcoming:
        if not groups or groups[-1]['date'] != c['release']:
            groups.append({'date': c['release'], 'items': []})
        groups[-1]['items'].append(c)
    return render(request, 'release_calendar.html', {'groups': groups})

def top_movies(request):
    """Movies ranked by their average star rating from this site's own reviews."""
    rated = [c for c in build_movie_cards() if c['avg']]
    rated.sort(key=lambda c: (-c['avg'], -c['count']))
    return render(request, 'top_movies.html', {'cards': rated[:100]})

def movie_detail(request, id):
    card = next((c for c in build_movie_cards() if c['movie'].id == id), None)
    if card is None:
        raise Http404("Movie not found")
    return render(request, 'movie_detail.html', {'hero': card, 'page_title': card['movie'].movi_name})

HOME_ROW_LIMIT = 10   # how many posters show under "More recent movies" before "See all movies" is needed
HOME_HERO_SLIDES = 5  # how many movies rotate through the top banner

def home_context():
    cards = build_movie_cards()
    if not cards:
        return {'hero': None, 'slides': [], 'rest': [], 'more_count': 0}

    # The banner's first slide is the newest released movie (not an upcoming one) when there is one,
    # same choice as before; the rest of the rotation is just the next most recent movies.
    pick = next((c for c in cards if not c['upcoming']), cards[0])
    ordered = [pick] + [c for c in cards if c is not pick]
    slides = ordered[:HOME_HERO_SLIDES]

    slide_ids = {s['movie'].id for s in slides}
    rest = [c for c in cards if c['movie'].id not in slide_ids]
    return {'hero': slides[0], 'slides': slides, 'rest': rest[:HOME_ROW_LIMIT], 'more_count': max(len(rest) - HOME_ROW_LIMIT, 0)}


def index(request):
    tmdb.maybe_auto_sync()
    return render(request,'index.html',home_context())

def login_page(request):
    error=""
    if request.method == "POST":
        ur = request.POST['uname']
        pd = request.POST['pwd']
        user = auth.authenticate(username=ur,password=pd)
        try:
            if user.is_staff:
                auth.login(request,user)
                error = "no"
            elif user is not None:
                auth.login(request,user)
                return redirect('user_home')
                error = "not"
            else:
                error = "yes"
        except:
            error = "yes"
    d = {'error':error}
    return render(request,'login_page.html',d)

def signup(request):
    error = ""
    if request.method=='POST':
        f=request.POST['fname']
        l=request.POST['lname']
        e = request.POST['email']
        con = request.POST['contact']
        p = request.POST['pwd']
        gen = request.POST['gender']
        i=request.FILES['image']
        addr=request.POST['address']
        d=request.POST['dob']
        try:
            user=User.objects.create_user(first_name=f,last_name=l,username=e,password=p)
            Signup.objects.create(user=user,mobile=con,image=i,gender=gen,address=addr,dob=d)
            error="no"
        except:
            error="yes"
    d={'error':error}
    return render(request,'signup.html',d)

@staff_only
def admin_home(request):
    context = {
        'movie_count': Movie.objects.count(),
        'user_count': Signup.objects.count(),
        'review_count': Review.objects.count(),
        'message_count': Feedback.objects.count() + Contact.objects.count(),
        'recent_reviews': Review.objects.order_by('-id')[:6],
        'sync': tmdb.status(),
        'backlog': tmdb.backlog_status(),
    }
    return render(request,'admin_home.html',context)

def user_home(request):
    tmdb.maybe_auto_sync()
    return render(request,'user_home.html',home_context())

def logout(request):
    auth.logout(request)
    return redirect('/') 

@staff_only
def sync_movies(request):
    if request.method == 'POST':
        tmdb.start_background_sync(force=True)
    return redirect('admin_home')

@staff_only
def backlog_sync_movies(request):
    if request.method == 'POST':
        tmdb.start_backlog_sync(force=True)
    return redirect('admin_home')

@staff_only
def view_user(request):
    if not request.user.is_authenticated:
        return redirect('login_page')
    data = Signup.objects.all()
    d = {'data':data}
    return render(request,'view_user.html',d)

@staff_only
def delete_user(request,pid):
    if not request.user.is_authenticated:
        return redirect('login_page')
    student = User.objects.get(id=pid)
    student.delete()
    return redirect('view_user')

@staff_only
def add_movie(request):
    if not request.user.is_authenticated:
        return redirect('login_page')
    error=""
    if request.method=='POST':
        n = request.POST['mname']
        p = request.POST['hname']
        rt = request.POST['hiname']
        s = request.POST['rdate']
        i = request.FILES['poster']
        ds = request.POST.get('description','').strip()
        try:
            Movie.objects.create(movi_name=n,hero_name=p,heroin_name=rt,rdate=s,image=i,description=ds)
            error="no"
        except:
            error="yes"
    d={'error':error}
    return render(request,'add_movie.html',d)

@staff_only
def view_movie_admin(request):
    return render(request,'view_movie_admin.html',{'cards':build_movie_cards()})

def view_movie_user(request):
    return render(request,'view_movie_user.html',{'cards':build_movie_cards()})

@staff_only
def delete_movie(request,id):
    data=Movie.objects.get(id=id)
    data.delete()
    return redirect('view_movie_admin')

@staff_only
def edit_movie(request,id):
    if not request.user.is_authenticated:
        return redirect('admin_login')
    error=""
    data =Movie.objects.get(id=id)
    if request.method=='POST':
        n = request.POST['roomno']
        p = request.POST['hero']
        rt = request.POST['heroin']
        s = request.POST['rdate']
        data.movi_name = n
        data.hero_name = p
        data.heroin_name = rt
        data.rdate = s
        data.description = request.POST.get('description','').strip()
        try:
            data.save()
            error="no"
        except:
            error="yes"
    d = {'data':data,'error':error}
    return render(request,'edit_movie.html',d)

@staff_only
def change_poster(request,id):
    if not request.user.is_authenticated:
        return redirect('login_page')
    error=""
    data = Movie.objects.get(id=id)
    if request.method == 'POST':
        l = request.FILES['image']
        data.image = l
        try:
            data.save()
            error="no"
        except:
            error="yes"
    d = {'error': error,'data':data}
    return render(request,'change_poster.html',d)

@staff_only
def change_passwordadmin(request):
    if not request.user.is_authenticated:
        return redirect('user_login')
    error=""
    if request.method=="POST":
        c = request.POST['currentpassword']
        n = request.POST['newpassword']
        try:
            u = User.objects.get(id=request.user.id)
            if u.check_password(c):
                u.set_password(n)
                u.save()
                error="no"
            else:
                error="not"
        except:
            error="yes"
    d = {'error':error}
    return render(request,'change_passwordadmin.html',d)

def feedback(request):
    if not request.user.is_authenticated:
        return redirect('feedback')
    error=""
    if request.method=='POST':
        n = request.POST['fname']
        p = request.POST['fphone']
        e = request.POST['femail']
        c = request.POST['fcomment']
        try:
            Feedback.objects.create(feedback_name=n,feedback_contact=p,feedback_email=e,feedback_comment=c)
            error = "no"
        except:
            error="yes"
    d = {'error':error}
    return render(request,'feedback.html',d)

def change_passworduser(request):
    if not request.user.is_authenticated:
        return redirect('user_login')
    error=""
    if request.method=="POST":
        c = request.POST['currentpassword']
        n = request.POST['newpassword']
        try:
            u = User.objects.get(id=request.user.id)
            if u.check_password(c):
                u.set_password(n)
                u.save()
                error="no"
            else:
                error="not"
        except:
            error="yes"
    d = {'error':error}
    return render(request,'change_passworduser.html',d)

def user_profile(request):
    if not request.user.is_authenticated:
        return redirect('login_page')
    user = request.user
    data = Signup.objects.get(user=user)
    error=""
    if request.method=='POST':
        f=request.POST['fname']
        l=request.POST['lname']
        con=request.POST['contact']
        gen=request.POST['gender']

        data.user.first_name = f
        data.user.last_name = l
        data.mobile = con
        data.gender = gen

        try:
            data.save()
            data.user.save()
            error="no"
        except:
            error="yes"

        try:
            i = request.FILES['image']
            data.image = i
            data.save()
            error="no"
        except:
            pass
    d = {'data':data,'error':error}
    return render(request,'user_profile.html',d)

def add_review_user(request,id):
    user=request.user
    data=Movie.objects.get(id=id)
    error=""
    try:
        upcoming = datetime.strptime(data.rdate, '%Y-%m-%d').date() > date.today()
    except (TypeError, ValueError):
        upcoming = False
    if request.method=='POST' and upcoming:
        return render(request,'add_review_user.html',{'data':data,'error':error,'upcoming':upcoming})
    if request.method=='POST' and not upcoming:
        s=request.POST['star']
        r=request.POST['review']
        f=user.first_name+' '+user.last_name
        e=user.username
        m=data.movi_name
        fk, conf = classify_review(r)
        if fk is None:
            # ML model isn't available for some reason: fall back to the old keyword check
            fk = 'Fake' if ('not clear' in r or 'audible' in r or 'poor quality' in r or 'dubbing' in r) else 'Real'
        try:
            Review.objects.create(mname=m,fake=fk,star=s,review=r,rname=f,remail=e,rid=id,confidence=conf)
            error="no"
        except:
            error="yes"
    d={'data':data,'error':error,'upcoming':upcoming}
    return render(request,'add_review_user.html',d)

def view_review_user(request,id):
    data=Movie.objects.get(id=id)
    data2=Review.objects.all()
    a=0
    b=0
    for i in data2:
        if int(i.rid)==id:
            a=int(i.star)+a
            b+=1
    a = a//b if b else 0
    d={'data':data,'data2':data2,'a':a}
    return render(request,'view_review_user.html',d)

@staff_only
def view_feedback(request):
    if not request.user.is_authenticated:
        return redirect('login_page')
    data = Feedback.objects.all()
    data2 = Contact.objects.all()
    d = {'data':data,'data2':data2}
    return render(request,'view_feedback.html',d)

@staff_only
def delete_contact(request,id):
    if not request.user.is_authenticated:
        return redirect('login_page')
    feedback = Contact.objects.get(id=id)
    feedback.delete()
    return redirect('view_feedback')

@staff_only
def delete_feedback(request,id):
    if not request.user.is_authenticated:
        return redirect('login_page')
    feedback = Feedback.objects.get(id=id)
    feedback.delete()
    return redirect('view_feedback')

@staff_only
def view_review_admin(request,id):
    data = Movie.objects.get(id=id)
    reviews = Review.objects.filter(rid=str(id)).order_by('-id')
    stars = [int(r.star) for r in reviews if str(r.star).isdigit()]
    avg = round(sum(stars) / len(stars), 1) if stars else None
    d = {'data': data, 'reviews': reviews, 'avg': avg,
         'stars_pct': int(avg * 20) if avg else 0, 'count': len(reviews)}
    return render(request,'view_review_admin.html',d)


@staff_only
def detect_review(request):
    review_data = []
    for review in Review.objects.all():
        label, confidence = classify_review(review.review)
        prediction = 1 if label == 'Real' else 0  # None also falls here if the model is unavailable
        review_data.append((review, prediction, confidence))

    context = {'review_data': review_data}
    return render(request, 'detect_review.html', context)
    




@staff_only
def delete_review(request,id):
    data=Review.objects.get(id=id)
    data.delete()
    d={'data':data}
    return redirect('detect_review')

def contact(request):
    error=""
    if request.method=='POST':
        n = request.POST['cname']
        pn = request.POST['cphone']
        e = request.POST['cemail']
        p = request.POST['cpurpose']
        try:
            Contact.objects.create(con_name=n,con_mobile=pn,con_email=e,con_purpose=p)
            error = "no"
        except:
            error="yes"
    d = {'error':error}
    return render(request,'contact.html',d)