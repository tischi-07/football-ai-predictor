import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import requests
import streamlit as st

st.set_page_config(page_title='Football AI Predictor', page_icon='⚽', layout='centered')
st.title('⚽ Football AI Predictor')
st.caption('Zwei automatisch ausgewählte Spiele · vier statistische Ergebnistipps je Spiel')
st.info('Prototyp: Die vier Modelle sind statistische Varianten, noch keine trainierten Machine-Learning-KIs. Exakte Ergebnisse sind unsicher.')

LEAGUES = {'PL':'Premier League', 'BL1':'Bundesliga', 'PD':'La Liga', 'SA':'Serie A', 'FL1':'Ligue 1', 'DED':'Eredivisie', 'PPL':'Portugal', 'ELC':'Championship'}

@st.cache_data(ttl=3600, show_spinner=False)
def fetch_league(code, token):
    r = requests.get(f'https://api.football-data.org/v4/competitions/{code}/matches',
                     headers={'X-Auth-Token': token}, timeout=20)
    if r.status_code != 200:
        detail = {401:'Ungültiger API-Schlüssel', 403:'Liga im API-Tarif nicht freigeschaltet', 429:'API-Limit erreicht'}.get(r.status_code, f'HTTP {r.status_code}')
        raise RuntimeError(f'{code}: {detail}')
    return r.json().get('matches', [])

def completed(match):
    score = (match.get('score') or {}).get('fullTime') or {}
    return match.get('status') == 'FINISHED' and isinstance(score.get('home'), int) and isinstance(score.get('away'), int)

def team_matches(history, team_id, home_only=None):
    matches = [m for m in history if m['homeTeam']['id'] == team_id or m['awayTeam']['id'] == team_id]
    if home_only is not None:
        matches = [m for m in matches if (m['homeTeam']['id'] == team_id) == home_only]
    return sorted(matches, key=lambda m: m['utcDate'])

def rates(matches, team_id):
    goals_for, goals_against = [], []
    for m in matches:
        s = m['score']['fullTime']
        home = m['homeTeam']['id'] == team_id
        goals_for.append(s['home'] if home else s['away'])
        goals_against.append(s['away'] if home else s['home'])
    if not goals_for:
        return None
    return sum(goals_for)/len(goals_for), sum(goals_against)/len(goals_against)

def clamp(value):
    return max(0.2, min(4.5, value))

def poisson_top(home_goals, away_goals):
    possibilities = []
    for h in range(9):
        for a in range(9):
            p = math.exp(-home_goals) * home_goals**h/math.factorial(h) * math.exp(-away_goals) * away_goals**a/math.factorial(a)
            possibilities.append((p, h, a))
    return max(possibilities)

def forecast(match, history):
    hid, aid = match['homeTeam']['id'], match['awayTeam']['id']
    hm, am = team_matches(history, hid), team_matches(history, aid)
    if min(len(hm), len(am)) < 4:
        return None
    h_all, a_all = rates(hm, hid), rates(am, aid)
    h_recent, a_recent = rates(hm[-5:], hid), rates(am[-5:], aid)
    h_venue = rates(team_matches(history, hid, True), hid) or h_all
    a_venue = rates(team_matches(history, aid, False), aid) or a_all
    def pair(h, a):
        return clamp((h[0]+a[1])/2 * 1.08), clamp((a[0]+h[1])/2 * 0.94)
    overall = pair(h_all, a_all)
    recent = pair(h_recent, a_recent)
    venue = pair(h_venue, a_venue)
    combined = (0.3*overall[0]+0.3*recent[0]+0.4*venue[0],
                0.3*overall[1]+0.3*recent[1]+0.4*venue[1])
    models = [('Saisonstatistik', overall), ('Letzte 5 Spiele', recent),
              ('Heim-/Auswärtsform', venue), ('Kombinationsmodell', combined)]
    tips = []
    for label, (x, y) in models:
        probability, h, a = poisson_top(x, y)
        tips.append((label, f'{h}:{a}', probability))
    return tips, min(len(hm), len(am)), max(t[2] for t in tips)

try:
    secret = st.secrets.get('FOOTBALL_API_TOKEN', '')
except Exception:
    secret = ''
token = secret or st.text_input('Dein football-data.org API-Schlüssel', type='password', help='Schlüssel wird nur für API-Anfragen verwendet. Für die veröffentlichte App am besten in Streamlit Secrets hinterlegen.')

with st.expander('Welche Ligen werden geprüft?'):
    selected = st.multiselect('Ligen', options=list(LEAGUES), default=['PL','BL1','PD','SA','FL1','DED','PPL','ELC'], format_func=lambda c: LEAGUES[c])

if not token:
    st.warning('Bitte zuerst einen kostenlosen API-Schlüssel von football-data.org eintragen. Eine Anleitung liegt in der ZIP-Datei.')
    st.stop()

if st.button('🔄 Spiele und Prognosen laden', type='primary', use_container_width=True):
    st.session_state['run'] = True
if not st.session_state.get('run'):
    st.stop()

if not selected:
    st.warning('Bitte mindestens eine Liga auswählen.')
    st.stop()

now = datetime.now(timezone.utc)
found, errors = [], []
with st.spinner('Aktuelle Begegnungen und bisherige Ergebnisse werden geprüft …'):
    for code in selected:
        try:
            matches = fetch_league(code, token)
            history = [m for m in matches if completed(m) and datetime.fromisoformat(m['utcDate'].replace('Z','+00:00')) < now]
            upcoming = [m for m in matches if m.get('status') in ('SCHEDULED','TIMED')
                        and now <= datetime.fromisoformat(m['utcDate'].replace('Z','+00:00')) <= now+timedelta(days=7)]
            for m in upcoming:
                prediction = forecast(m, history)
                if prediction:
                    tips, sample, confidence = prediction
                    when = datetime.fromisoformat(m['utcDate'].replace('Z','+00:00'))
                    found.append((when, -sample, -confidence, code, m, tips, sample))
        except (requests.RequestException, RuntimeError, ValueError, KeyError) as exc:
            errors.append(str(exc))

# Zuerst die zeitnahen Spiele, dann diejenigen mit mehr Daten.
found.sort(key=lambda x: (x[0].date(), x[1], x[2]))
chosen = found[:2]
if not chosen:
    st.warning('Keine zwei geeigneten kommenden Spiele mit genügend aktuellen Saisondaten gefunden. Versuche andere Ligen oder einen späteren Tag.')
else:
    st.success(f'{len(chosen)} geeignete Spiele ausgewählt')
    for i, (when, _, __, code, m, tips, sample) in enumerate(chosen, 1):
        local = when.astimezone(ZoneInfo('Europe/Vienna'))
        st.subheader(f'🏆 Spiel {i}: {m["homeTeam"]["name"]} – {m["awayTeam"]["name"]}')
        st.caption(f'{LEAGUES[code]} · {local:%d.%m.%Y, %H:%M} Uhr (Österreich) · mindestens {sample} Saisonspiele je Team')
        for label, result, probability in tips:
            st.write(f'**{label}: {result}** · geschätzte Modellwahrscheinlichkeit {probability:.1%}')
        st.divider()
if errors:
    with st.expander(f'Hinweise zur Datenabfrage ({len(errors)})'):
        for error in errors:
            st.write('•', error)
st.caption('Auswahl: kommende 7 Tage, bevorzugt frühere Spieltage und bessere Datenabdeckung. Keine Garantie für richtige Tipps. Die App speichert keine historischen Prognosen und aktualisiert beim Öffnen/Laden; kein Hintergrund-Zeitplan.')
