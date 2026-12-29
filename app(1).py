import math
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
import requests
import streamlit as st
st.set_page_config(page_title='Football AI Predictor',page_icon='⚽')
st.title('⚽ Football AI Predictor')
page = st.radio('Menü', ['⚽ Aktuelle Prognosen', '📜 Vergangene Prognosen', '📊 KI-Statistiken'], horizontal=True)
st.caption('Zwei automatisch ausgewählte Spiele · vier statistische Ergebnistipps je Spiel')
LEAGUES={'PL':'Premier League','BL1':'Bundesliga','PD':'La Liga','SA':'Serie A','FL1':'Ligue 1','DED':'Eredivisie','PPL':'Portugal','ELC':'Championship'}
@st.cache_data(ttl=3600)
def fetch_league(code,token):
 r=requests.get(f'https://api.football-data.org/v4/competitions/{code}/matches',headers={'X-Auth-Token':token},timeout=20)
 r.raise_for_status()
 return r.json().get('matches',[])
def completed(m):
 s=(m.get('score') or {}).get('fullTime') or {}
 return m.get('status')=='FINISHED' and isinstance(s.get('home'),int) and isinstance(s.get('away'),int)
def team_matches(history,tid,venue=None):
 out=[m for m in history if tid in (m['homeTeam']['id'],m['awayTeam']['id']) and (venue is None or (m['homeTeam']['id']==tid)==venue)]
 return sorted(out,key=lambda m:m['utcDate'])
def rates(matches,tid):
 if not matches:return None
 gf=[];ga=[]
 for m in matches:
  s=m['score']['fullTime'];home=m['homeTeam']['id']==tid
  gf.append(s['home'] if home else s['away']);ga.append(s['away'] if home else s['home'])
 return sum(gf)/len(gf),sum(ga)/len(ga)
def poisson_top(h,a):
 return max((math.exp(-h-a)*h**i*a**j/math.factorial(i)/math.factorial(j),i,j) for i in range(9) for j in range(9))
def forecast(m,history):
 h=m['homeTeam']['id'];a=m['awayTeam']['id'];hm=team_matches(history,h);am=team_matches(history,a)
 if min(len(hm),len(am))<4:return None
 def pair(x,y):return max(.2,min(4.5,(x[0]+y[1])/2*1.08)),max(.2,min(4.5,(y[0]+x[1])/2*.94))
 overall=pair(rates(hm,h),rates(am,a));recent=pair(rates(hm[-5:],h),rates(am[-5:],a))
 venue=pair(rates(team_matches(history,h,True),h) or rates(hm,h),rates(team_matches(history,a,False),a) or rates(am,a))
 combined=tuple(.3*overall[i]+.3*recent[i]+.4*venue[i] for i in (0,1))
 tips=[]
 for label,(x,y) in [('Saisonstatistik',overall),('Letzte 5 Spiele',recent),('Heim-/Auswärtsform',venue),('Kombinationsmodell',combined)]:
  p,i,j=poisson_top(x,y);tips.append((label,f'{i}:{j}',p))
 return tips,min(len(hm),len(am)),max(t[2] for t in tips)
def db_settings():
    try:
        return st.secrets.get('SUPABASE_URL', '').rstrip('/'), st.secrets.get('SUPABASE_SERVICE_ROLE_KEY', '')
    except Exception:
        return '', ''

def db_request(method, endpoint, payload=None, params=None):
    url, key = db_settings()
    if not url or not key:
        raise RuntimeError('Datenbank noch nicht eingerichtet. Anleitung: DATENBANK_EINRICHTEN.md')
    headers = {'apikey': key, 'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}
    if method == 'POST':
        headers['Prefer'] = 'resolution=ignore-duplicates,return=minimal'
    response = requests.request(method, url + '/rest/v1/' + endpoint, headers=headers,
                                json=payload, params=params, timeout=20)
    if not response.ok:
        raise RuntimeError('Datenbankfehler (HTTP ' + str(response.status_code) + '). Prüfe Tabelle und Zugangsdaten.')
    return response.json() if response.content else []

def save_forecasts(chosen):
    rows = []
    for when, _, __, code, match, tips, sample in chosen:
        for label, result, probability in tips:
            rows.append({'match_id': match['id'], 'kickoff': when.isoformat(),
                         'league': LEAGUES[code], 'home_team': match['homeTeam']['name'],
                         'away_team': match['awayTeam']['name'], 'model': label,
                         'prediction': result, 'probability': round(probability, 6)})
    if rows:
        db_request('POST', 'predictions', payload=rows)

def show_history():
    st.subheader('📜 Vergangene Prognosen')
    try:
        records = db_request('GET', 'predictions', params={'select':'*','order':'kickoff.desc','limit':'500'})
    except (RuntimeError, requests.RequestException) as exc:
        st.warning(str(exc))
        return
    if not records:
        st.info('Noch keine Prognosen gespeichert. Lade zuerst aktuelle Prognosen.')
        return
    grouped = {}
    for r in records:
        grouped.setdefault(r['match_id'], []).append(r)
    for match_id, rows in grouped.items():
        r = rows[0]
        dt = datetime.fromisoformat(r['kickoff'].replace('Z','+00:00')).astimezone(ZoneInfo('Europe/Vienna'))
        with st.expander(f"{dt:%d.%m.%Y} · {r['home_team']} – {r['away_team']}"):
            st.caption(r['league'])
            actual = r.get('actual_score')
            st.write('Endergebnis:', actual or '⏳ Noch nicht abgeglichen')
            for item in rows:
                status = ('✅' if item['prediction'] == actual else '❌') if actual else '⏳'
                st.write(f"{status} **{item['model']}**: {item['prediction']}")

def show_statistics():
    st.subheader('📊 KI-Statistiken')
    try:
        records = db_request('GET', 'predictions', params={'select':'model,prediction,actual_score','limit':'5000'})
    except (RuntimeError, requests.RequestException) as exc:
        st.warning(str(exc))
        return
    st.metric('Gespeicherte Tipps', len(records))
    checked = [r for r in records if r.get('actual_score')]
    st.metric('Davon ausgewertet', len(checked))
    if not checked:
        st.info('Noch keine abgeschlossenen Spiele abgeglichen.')
        return
    for model in ['Saisonstatistik', 'Letzte 5 Spiele', 'Heim-/Auswärtsform', 'Kombinationsmodell']:
        items = [r for r in checked if r['model'] == model]
        if items:
            hits = sum(r['prediction'] == r['actual_score'] for r in items)
            st.write(f'**{model}:** {hits}/{len(items)} exakt richtig ({hits/len(items):.1%})')

def sync_results(token):
    records = db_request('GET', 'predictions', params={'select':'match_id','actual_score':'is.null','limit':'500'})
    ids = sorted({r['match_id'] for r in records})
    changed = 0
    for match_id in ids[:8]:  # bewusst wenige API-Aufrufe je Klick
        r = requests.get(f'https://api.football-data.org/v4/matches/{match_id}',
                         headers={'X-Auth-Token':token}, timeout=20)
        if r.status_code != 200:
            continue
        m = r.json()
        if completed(m):
            score = m['score']['fullTime']
            db_request('PATCH', 'predictions', payload={'actual_score':f"{score['home']}:{score['away']}"},
                       params={'match_id':f'eq.{match_id}','actual_score':'is.null'})
            changed += 1
    return changed

if page == '📜 Vergangene Prognosen':
    show_history()
    st.stop()
if page == '📊 KI-Statistiken':
    show_statistics()
    st.stop()

try:secret=st.secrets.get('FOOTBALL_API_TOKEN','')
except Exception:secret=''
token=secret or st.text_input('Dein football-data.org API-Schlüssel',type='password')
with st.expander('Welche Ligen werden geprüft?'):
 selected=st.multiselect('Ligen',list(LEAGUES),default=list(LEAGUES),format_func=lambda c:LEAGUES[c])
if not token:
 st.warning('Bitte zuerst einen API-Schlüssel von football-data.org eintragen.')
 st.stop()
if st.button('🔄 Spiele und Prognosen laden',type='primary'):st.session_state['run']=True
if not st.session_state.get('run'):st.stop()
now=datetime.now(timezone.utc);found=[];errors=[]
with st.spinner('Spiele werden analysiert …'):
 for code in selected:
  try:
   matches=fetch_league(code,token)
   history=[m for m in matches if completed(m) and datetime.fromisoformat(m['utcDate'].replace('Z','+00:00'))<now]
   for m in matches:
    when=datetime.fromisoformat(m['utcDate'].replace('Z','+00:00'))
    if m.get('status') not in ('SCHEDULED','TIMED') or not now<=when<=now+timedelta(days=7):continue
    prediction=forecast(m,history)
    if prediction:
     tips,sample,confidence=prediction;found.append((when,-sample,-confidence,code,m,tips,sample))
  except (requests.RequestException,ValueError,KeyError) as exc:errors.append(f'{code}: {exc}')
found.sort(key=lambda x:(x[0].date(),x[1],x[2]));chosen=found[:2]
if not chosen:st.warning('Keine geeigneten kommenden Spiele gefunden.')
else:
 st.success(f'{len(chosen)} geeignete Spiele ausgewählt')
 for i,(when,_,__,code,m,tips,sample) in enumerate(chosen,1):
  local=when.astimezone(ZoneInfo('Europe/Vienna'))
  st.subheader(f'🏆 Spiel {i}: {m["homeTeam"]["name"]} – {m["awayTeam"]["name"]}')
  st.caption(f'{LEAGUES[code]} · {local:%d.%m.%Y, %H:%M} Uhr · mindestens {sample} Saisonspiele je Team')
  for label,result,p in tips:st.write(f'**{label}: {result}** · geschätzte Modellwahrscheinlichkeit {p:.1%}')
if errors:
 with st.expander('API-Hinweise'):
  for error in errors:st.write(error)
st.caption('Statistische Schätzungen, keine Garantie. Kein Hintergrund-Zeitplan.')

if db_settings()[0] and db_settings()[1]:
    if st.button('✅ Endergebnisse abgleichen (max. 8 Spiele)'):
        try:
            count = sync_results(token)
            st.success(f'{count} abgeschlossene Spiele aktualisiert.')
        except (RuntimeError, requests.RequestException) as exc:
            st.error(str(exc))
