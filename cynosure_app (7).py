
import json, re, csv, io
from datetime import datetime, timedelta
from pathlib import Path
import streamlit as st

APP_TITLE = "Cynosure 2025 — Secure Event Portal"

# ---------------- Core utils ----------------
def norm(s:str)->str:
    if not s: return ""
    s = s.strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s

def ekey(name:str)->str: return norm(name)
def nkey(name:str)->str: return norm(name)

# ---------------- Data ----------------
DATA_PATH = Path(__file__).with_name("cynosure_events.json")
if not DATA_PATH.exists():
    st.error("Missing cynosure_events.json next to the app file."); st.stop()
EVENTS = json.loads(DATA_PATH.read_text(encoding="utf-8")).get("events", [])
EVENTS_BY_KEY = {ekey(ev["name"]): ev for ev in EVENTS}

STORE_PATH = Path(__file__).with_name("participants_store.json")
DEFAULT_STORE = {"participants": [], "messages": [], "completions": [], "sessions": [], "event_meta": {}, "updated_at": datetime.now().isoformat()}

def load_store():
    if not STORE_PATH.exists():
        STORE_PATH.write_text(json.dumps(DEFAULT_STORE, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        store = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except Exception:
        store = dict(DEFAULT_STORE)
    changed = False
    # Backfill fields
    for p in store.get("participants", []):
        if "name_key" not in p: p["name_key"]=nkey(p.get("name","")); changed=True
        if "event_key" not in p: p["event_key"]=ekey(p.get("event","")); changed=True
        p.setdefault("email",""); p.setdefault("subcat",""); p.setdefault("grade",""); p.setdefault("phone","")
    for m in store.get("messages", []):
        m.setdefault("to_key", nkey(m.get("to",""))); m.setdefault("from_key", nkey(m.get("from",""))); m.setdefault("event_key", ekey(m.get("event","")))
    store.setdefault("event_meta", {})
    if changed: save_store(store)
    return store

def save_store(store):
    store["updated_at"] = datetime.now().isoformat()
    STORE_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")

def upsert_session(name, role):
    store = load_store(); now = datetime.now().isoformat()
    nk = nkey(name); found=False
    for s in store.get('sessions', []):
        if s.get('name_key')==nk:
            s['name']=name; s['role']=role; s['last_seen']=now; found=True; break
    if not found:
        store.setdefault('sessions', []).append({'name':name,'name_key':nk,'role':role,'last_seen':now})
    save_store(store)

# One-time seed for testing: add a demo participant if store empty
def maybe_seed():
    store = load_store()
    if not store["participants"] and EVENTS:
        demo = {"event": EVENTS[0]["name"], "event_key": ekey(EVENTS[0]["name"]), "name": "Demo User", "name_key": nkey("Demo User"),
                "phone":"", "email":"", "grade":"", "subcat":""}
        store["participants"].append(demo)
        save_store(store)
maybe_seed()

# ---------------- Time helpers ----------------

def parse_datetime_fields(ev):
    text_date = ev.get("date") or ev.get("date_info_duty","")
    text_time = ev.get("time","")
    up_date = (text_date or "").upper()
    # Determine day
    day = None
    if "BOTH" in up_date: 
        day = None  # handle below via times
    elif "FRIDAY" in up_date or "26" in up_date: 
        day = "2025-09-26"
    elif "SATURDAY" in up_date or "27" in up_date: 
        day = "2025-09-27"

    # Find times (supports '12:00 NOON', '10:00 A.M.', '1:00 p.m.')
    tpat = re.compile(r'(\d{1,2}:\d{2}\s*(?:A\.M\.|P\.M\.|AM|PM|Noon|NOON)|\d{1,2}\s*(?:A\.M\.|P\.M\.|AM|PM))')
    times = [m.group(1) for m in tpat.finditer(text_time)]
    # Normalize NOON & AM/PM punctuation
    def tparse(s):
        s = s.replace("A.M.","AM").replace("P.M.","PM").replace("NOON","12:00 PM").replace("Noon","12:00 PM")
        s = re.sub(r'(?<=\d)\s*(AM|PM)$', r' \1', s)  # '1PM' -> '1 PM'
        for fmt in ("%I:%M %p", "%I %p"):
            try: 
                from datetime import datetime
                return datetime.strptime(s.strip(), fmt).time()
            except: 
                continue
        return None

    start_day = end_day = day
    # If string mentions Day 1/Day 2 with separate times
    up_combo = (up_date + " " + text_time.upper())
    if "DAY 1" in up_combo and "DAY 2" in up_combo:
        start_day = "2025-09-26"; end_day = "2025-09-27"

    stime = tparse(times[0]) if len(times)>=1 else None
    etime = tparse(times[1]) if len(times)>=2 else None

    from datetime import datetime, timedelta
    sdt = edt = None
    if start_day and stime:
        sdt = datetime.strptime(start_day, "%Y-%m-%d").replace(hour=stime.hour, minute=stime.minute)
    elif start_day:
        sdt = datetime.strptime(start_day, "%Y-%m-%d").replace(hour=9, minute=0)

    if end_day and etime:
        edt = datetime.strptime(end_day, "%Y-%m-%d").replace(hour=etime.hour, minute=etime.minute)
    elif sdt and not etime:
        edt = sdt + timedelta(hours=2)  # default duration

    return sdt, edt


def badge(sdt, edt):
    now = datetime.now()
    if not sdt: return "⏱️ Time TBD"
    if now < sdt:
        d = sdt - now; return f"🕒 Starts in {int(d.total_seconds()//3600)}h {int((d.total_seconds()%3600)//60)}m"
    if edt and now > edt: return "✅ Completed"
    return "🔴 On-going"

# ---------------- Auth Gate ----------------
st.set_page_config(page_title=APP_TITLE, layout="wide")
st.title(APP_TITLE)
st.info(f"🕒 Now: {datetime.now().strftime('%a %d %b %Y, %I:%M %p')}")
st.caption("Enter your **full name**. Case is ignored. Admins must enter password + name.")

store = load_store()

mode = st.radio("Login as", ["Participant", "Admin"], horizontal=True)
authorized = False
is_admin = False
current_user = None
admin_name = None

if mode == "Admin":
    pwd = st.text_input("Admin password", type="password")
    if pwd == "vxxxk":
        admin_name = st.text_input("Admin full name").strip()
        if admin_name:
            is_admin = True; authorized = True
            upsert_session(admin_name, 'admin')
            st.success(f"Hello {admin_name}! Admin mode enabled.")
    elif pwd:
        st.error("Incorrect password.")
else:
    # Participant must exist in store to proceed
    candidate = st.text_input("Participant full name (must match what's saved)").strip()
    if candidate:
        nk = nkey(candidate)
        exists = any(p for p in store["participants"] if p["name_key"]==nk)
        if exists:
            current_user = candidate; authorized = True
            upsert_session(candidate, 'participant')
            # Hello message with soonest event status
            nk = nkey(candidate)
            my_evk = [p['event_key'] for p in load_store()['participants'] if p['name_key']==nk]
            soon = None
            for ek in my_evk:
                ev = EVENTS_BY_KEY.get(ek)
                if not ev: continue
                sd, ed = parse_datetime_fields(ev)
                if sd and (soon is None or sd < soon[0]):
                    soon = (sd, ed, ev)
            if soon:
                sd, ed, ev = soon
                now = datetime.now()
                if ed and now > ed:
                    st.success(f"Hello {candidate}, your event **{ev['name']}** is completed.")
                elif sd and now < sd:
                    d = sd - now
                    st.success(f"Hello {candidate}, your event **{ev['name']}** starts in {int(d.total_seconds()//3600)}h {int((d.total_seconds()%3600)//60)}m.")
                else:
                    st.success(f"Hello {candidate}, your event **{ev['name']}** is on-going.")
            else:
                st.warning("No events assigned to your name yet.")
        else:
            st.error("Name not found. Please ask Admin to add you to an event first.")

if not authorized:
    st.stop()

# ---------------- Common helpers after auth ----------------
def send_message(to_name, from_name, ev_name, text, to_role):
    if not text.strip(): return
    m = {"to": to_name, "to_key": nkey(to_name), "from": from_name, "from_key": nkey(from_name),
         "event": ev_name, "event_key": ekey(ev_name), "to_role": to_role, "text": text.strip(),
         "timestamp": datetime.now().isoformat()}
    st.session_state["_last_msg"] = m # ensure immediate UI reflect
    store = load_store(); store["messages"].append(m); save_store(store)

def get_thread(ev_k, p_k):
    msgs = load_store()["messages"]
    thread = [m for m in msgs if m.get("event_key")==ev_k and (m.get("to_key")==p_k or m.get("from_key")==p_k)]
    return sorted(thread, key=lambda x: x["timestamp"])

def event_participants(ev_name, subcat=None):
    evk = ekey(ev_name)
    plist = [p for p in load_store()["participants"] if p["event_key"]==evk]
    if subcat and subcat!="All":
        plist = [p for p in plist if (p.get("subcat") or "General")==subcat]
    return sorted(plist, key=lambda p: (p.get("subcat") or "General", p.get("name","").lower()))

def upsert_participant(ev_name, name, phone, email, grade, subcat):
    evk = ekey(ev_name); nk = nkey(name); sc = "" if subcat=="General" else subcat
    store = load_store()
    updated = False
    for p in store["participants"]:
        if p["event_key"]==evk and p["name_key"]==nk and (p.get("subcat") or "")==sc:
            p.update({"name":name.strip(),"phone":phone.strip(),"email":email.strip(),"grade":grade.strip(),"subcat":sc})
            updated = True; break
    if not updated:
        store["participants"].append({"event": ev_name, "event_key": evk, "name": name.strip(), "name_key": nk,
                                      "phone": phone.strip(), "email": email.strip(), "grade": grade.strip(), "subcat": sc})
    save_store(store)

def remove_participant(ev_name, name, subcat_display):
    evk = ekey(ev_name); nk = nkey(name); sc = "" if subcat_display=="General" else subcat_display
    store = load_store()
    store["participants"] = [p for p in store["participants"] if not (p["event_key"]==evk and p["name_key"]==nk and (p.get("subcat") or "")==sc)]
    save_store(store)

# ---------------- UI: Tabs ----------------
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(["🔎 Search", "🗓️ Timeline", "🧑‍🎓 Your Events", "✉️ Messages", "🟢 Online", "🗂️ Admin Data"])

def render_event_card(ev, is_admin=False, participant_name=None, admin_name=None):
    sdt, edt = parse_datetime_fields(ev)
    st.markdown(f"### {ev['name']}")
    c1,c2,c3 = st.columns([1,1,1])
    with c1:
        st.write(f"**Category:** {ev.get('category','')}")
        st.write(f"**Age:** {ev.get('age_category','')}")
    with c2:
        st.write(f"**Date:** {ev.get('date') or ev.get('date_info_duty','')}")
        st.write(f"**Time:** {ev.get('time','')}")
        st.write(f"**Venue:** {ev.get('venue','')}")
    with c3:
        st.write(f"**Teacher:** {ev.get('teacher_in_charge','')}")
        st.write(badge(sdt, edt))

    with st.expander("Brochure (word-for-word)"):
        st.code(ev.get("brochure_block","(Not found in brochure)"))
        # ICS download
        def _ics_bytes():
            def fmt(dt): return dt.strftime("%Y%m%dT%H%M%S")
            uid = f"{ekey(ev['name'])}@cynosure"
            body = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Cynosure//EN\nBEGIN:VEVENT\nUID:"+uid+"\nSUMMARY:"+ev['name']+"\n"
            if sdt: body += "DTSTART:"+fmt(sdt)+"\n"
            if edt: body += "DTEND:"+fmt(edt)+"\n"
            if ev.get("venue"): body += "LOCATION:"+ev['venue']+"\n"
            desc = ev.get("brochure_block","").replace("\n"," \\n ")
            body += "DESCRIPTION:"+desc[:1800]+"\nEND:VEVENT\nEND:VCALENDAR"
            return body.encode("utf-8")
        st.download_button("➕ Add to Calendar (.ics)", _ics_bytes(), file_name=f"{ev['name']}.ics", mime="text/calendar")

    st.divider()

    # Subcategories
    meta = load_store().get("event_meta", {}).get(ev["name"], {"subcategories":[]})
    subcats = ["General"] + meta.get("subcategories", [])

    st.subheader("Participants")
    colf, colm = st.columns([1,1])
    with colf:
        sub_filter = st.selectbox("Filter by category", ["All"] + subcats, key=f"flt_{ekey(ev['name'])}")
    with colm:
        if is_admin:
            with st.expander("Manage categories"):
                new_sc = st.text_input("Add category", key=f"addcat_{ekey(ev['name'])}").strip()
                if st.button("Add category", key=f"addsc_{ekey(ev['name'])}") and new_sc and new_sc not in subcats:
                    store = load_store()
                    store["event_meta"].setdefault(ev["name"], {"subcategories":[]})
                    store["event_meta"][ev["name"]]["subcategories"].append(new_sc)
                    save_store(store); st.success("Added.")
                if meta.get("subcategories"):
                    rm = st.selectbox("Remove category", ["--"]+meta["subcategories"], key=f"rmsc_{ekey(ev['name'])}")
                    if rm != "--":
                        store = load_store()
                        store["event_meta"][ev["name"]]["subcategories"] = [s for s in meta["subcategories"] if s!=rm]
                        save_store(store); st.warning(f"Removed {rm}")

    plist = event_participants(ev["name"], sub_filter)

    # Admin: Quick add & Bulk add (+)
    if is_admin:
        st.markdown("**Add/Update a participant**")
        with st.form(f"one_{ekey(ev['name'])}"):
            pname = st.text_input("Full name")
            phone = st.text_input("Phone")
            email = st.text_input("Email ID")
            grade = st.text_input("Grade / Std")
            sc = st.selectbox("Category", subcats, key=f"sub_{ekey(ev['name'])}")
            done = st.form_submit_button("Save")
        if done and pname.strip():
            upsert_participant(ev["name"], pname, phone, email, grade, sc); st.success("Saved.")

        # Bulk
        if f"rows_{ekey(ev['name'])}" not in st.session_state: st.session_state[f"rows_{ekey(ev['name'])}"]=1
        cA,cB,_ = st.columns([1,1,6])
        if cA.button("➕ Add row", key=f"plus_{ekey(ev['name'])}"):
            st.session_state[f"rows_{ekey(ev['name'])}"] += 1
        if cB.button("➖ Remove row", key=f"minus_{ekey(ev['name'])}"):
            st.session_state[f"rows_{ekey(ev['name'])}"] = max(1, st.session_state[f"rows_{ekey(ev['name'])}"]-1)
        rows = st.session_state[f"rows_{ekey(ev['name'])}"]
        bucket = []
        for i in range(rows):
            with st.expander(f"Row #{i+1}"):
                bn = st.text_input("Full name", key=f"bn_{ekey(ev['name'])}_{i}")
                bp = st.text_input("Phone", key=f"bp_{ekey(ev['name'])}_{i}")
                be = st.text_input("Email", key=f"be_{ekey(ev['name'])}_{i}")
                bg = st.text_input("Grade", key=f"bg_{ekey(ev['name'])}_{i}")
                bs = st.selectbox("Category", subcats, key=f"bs_{ekey(ev['name'])}_{i}")
                bucket.append((bn,bp,be,bg,bs))
        if st.button("Save all", key=f"saveall_{ekey(ev['name'])}"):
            cnt = 0
            for (bn,bp,be,bg,bs) in bucket:
                if bn.strip():
                    upsert_participant(ev["name"], bn, bp, be, bg, bs); cnt += 1
            st.success(f"Saved {cnt} participant(s).")

        # Remove current view participant
        if plist:
            rm = st.selectbox("Remove (current category view)", ["--"]+[p["name"] for p in plist], key=f"rm_{ekey(ev['name'])}")
            if rm!="--":
                remove_participant(ev["name"], rm, sub_filter if sub_filter!="All" else "General")
                st.warning(f"Removed {rm}")

    # Display roster & messaging
    if plist:
        for idx, p in enumerate(plist, start=1):
            c1,c2,c3,c4 = st.columns([2,2,1,3])
            with c1:
                st.write(f"{idx}. **{p['name']}** — _{p.get('subcat') or 'General'}_")
                st.caption(f"Grade: {p.get('grade','')}")
            with c2:
                st.write(p.get("phone","")); st.caption(p.get("email",""))
            with c3:
                if is_admin:
                    if st.button("Message", key=f"msg_{ekey(ev['name'])}_{idx}"):
                        st.session_state[f"open_{ekey(ev['name'])}_{idx}"]=True
            with c4:
                thread = get_thread(ekey(ev["name"]), p["name_key"])
                if thread:
                    last = thread[-1]; who = "Admin" if last["to_role"]=="participant" else last["from"]
                    st.caption(f"Last: {who}: {last['text'][:60]}{'...' if len(last['text'])>60 else ''}")

            if (participant_name and nkey(participant_name)==p["name_key"]) or st.session_state.get(f"open_{ekey(ev['name'])}_{idx}"):
                with st.expander(f"Thread with {p['name']}"):
                    thread = get_thread(ekey(ev["name"]), p["name_key"])
                    if not thread: st.caption("No messages yet.")
                    else:
                        for m in thread:
                            direction = ("Admin → You" if m["to_role"]=="participant" and m["to_key"]==p["name_key"] else f"{m['from']} → Admins")
                            st.markdown(f"**{m['timestamp']}** — {direction}")
                            st.write(m["text"])
                    if participant_name and nkey(participant_name)==p["name_key"]:
                        msg = st.text_area("Your message to Admins", key=f"pmsg_{ekey(ev['name'])}_{idx}")
                        if st.button("Send", key=f"psend_{ekey(ev['name'])}_{idx}") and msg.strip():
                            send_message("Admins", participant_name, ev["name"], msg, to_role="admin"); st.success("Sent.")
                    if is_admin and admin_name:
                        reply = st.text_area("Admin message", key=f"amsg_{ekey(ev['name'])}_{idx}")
                        if st.button("Send to participant", key=f"asend_{ekey(ev['name'])}_{idx}") and reply.strip():
                            send_message(p["name"], admin_name, ev["name"], reply, to_role="participant"); st.success("Sent.")
                            st.session_state[f"open_{ekey(ev['name'])}_{idx}"]=False

    # Participant self controls
    if participant_name:
        my = [p for p in event_participants(ev["name"]) if p["name_key"]==nkey(participant_name)]
        if my:
            st.subheader("Your Event Control")
            now = datetime.now()
            if sdt and now >= sdt and (not edt or now <= edt + timedelta(hours=1)):
                atv = st.checkbox("I am at the venue", key=f"venue_{ekey(ev['name'])}")
                if st.button("Mark event completed", key=f"done_{ekey(ev['name'])}"):
                    store = load_store()
                    store['completions'].append({
                        'event': ev['name'],
                        'event_key': ekey(ev['name']),
                        'name': participant_name,
                        'name_key': nkey(participant_name),
                        'timestamp': datetime.now().isoformat(),
                        'at_venue': bool(atv)
                    })
                    save_store(store)
                    st.success("Marked completed.")

with tab1:
    kind = st.radio("Search for", ["Events","Participants"], horizontal=True)
    if kind=="Events":
        q = st.text_input("Search events/teachers/keywords")
        cats = ["All"] + sorted({ev.get("category","") for ev in EVENTS})
        c1,c2 = st.columns([1,1])
        with c1: pick_cat = st.selectbox("Filter by category", cats, key="flt_cat_global")
        with c2: pick_day = st.selectbox("Filter by day", ["All","Day 1 (Fri 26 Sep)","Day 2 (Sat 27 Sep)"], key="flt_day_global")
        # Search
        res = []
        nq = norm(q or "")
        for ev in EVENTS:
            hay = " ".join([ev.get("name",""),ev.get("category",""),ev.get("age_category",""),
                            ev.get("teacher_in_charge",""),ev.get("brochure_block","")]).lower()
            ok = True if not nq else all(tok in hay for tok in nq.split())
            if pick_cat!="All": ok &= (ev.get("category","")==pick_cat)
            if pick_day!="All":
                ds = (ev.get("date") or ev.get("date_info_duty","")).upper()
                if pick_day.endswith("26 Sep"): ok &= ("FRIDAY" in ds or "26" in ds)
                else: ok &= ("SATURDAY" in ds or "27" in ds)
            if ok: res.append(ev)
        st.write(f"Found {len(res)} event(s).")
        for ev in res:
            with st.container(border=True):
                render_event_card(ev, is_admin=is_admin, participant_name=current_user, admin_name=admin_name)
    else:
        pq = st.text_input("Search participant name", key="search_participant_global").strip()
        store = load_store()
        hits = [p for p in store["participants"] if norm(pq) in p["name_key"]] if pq else []
        if pq and not hits: st.warning("No saved participant matches.")
        ev_keys = {p["event_key"] for p in hits}
        res = [EVENTS_BY_KEY[k] for k in ev_keys if k in EVENTS_BY_KEY]
        for ev in res:
            with st.container(border=True):
                render_event_card(ev, is_admin=is_admin, participant_name=current_user, admin_name=admin_name)

with tab2:
    st.subheader("Event Timeline")
    items = []
    for ev in EVENTS:
        sdt, edt = parse_datetime_fields(ev)
        items.append((sdt or datetime(2099,1,1), edt, ev))
    items.sort(key=lambda x: x[0])
    for sdt, edt, ev in items:
        l,r = st.columns([2,6])
        with l:
            st.markdown(f"**{ev['name']}**")
            st.caption(ev.get("category",""))
            st.write(ev.get("venue",""))
        with r:
            st.write(badge(sdt, edt))
            if sdt: st.write(f"Start: {sdt.strftime('%d %b %Y, %I:%M %p')}")
            if edt: st.write(f"End: {edt.strftime('%d %b %Y, %I:%M %p')}")
            st.caption(ev.get("time","") or ev.get("date_info_duty",""))

with tab3:
    if not current_user:
        st.info("Enter your name above.")
    else:
        nk = nkey(current_user)
        my_ev = [EVENTS_BY_KEY[p["event_key"]] for p in load_store()["participants"] if p["name_key"]==nk and p["event_key"] in EVENTS_BY_KEY]
        if not my_ev: st.warning("No events assigned to your name yet.")
        for ev in my_ev:
            with st.container(border=True):
                render_event_card(ev, is_admin=False, participant_name=current_user)

with tab4:
    st.subheader("All Messages")
    if current_user and not is_admin:
        nk = nkey(current_user)
        msgs = [m for m in load_store()["messages"] if (m["to_key"]==nk or m["from_key"]==nk)]
        if not msgs: st.caption("No messages yet."); 
        for m in sorted(msgs, key=lambda x: x["timestamp"], reverse=True):
            d = "Admin → You" if m["to_role"]=="participant" and m["to_key"]==nk else "You → Admins"
            st.markdown(f"**{m['timestamp']}** — {d} — **{m['event']}**")
            st.write(m["text"]); st.divider()
    else:
        who = st.text_input("Filter by participant (optional)", key="msg_admin_filter_name").strip().lower()
        evf = st.text_input("Filter by event (optional)", key="msg_admin_filter_event").strip().lower()
        msgs = load_store()["messages"]
        for m in sorted(msgs, key=lambda x: x["timestamp"], reverse=True):
            pn = (m.get("to","")+" "+m.get("from","")).lower()
            if who and who not in pn: continue
            if evf and evf not in m.get("event","").lower(): continue
            st.markdown(f"**{m['timestamp']}** — To *{m['to']}* from **{m['from']}** — **{m['event']}**")
            st.write(m["text"]); st.divider()

with tab5:
    st.subheader("Currently Online (last 5 minutes)")
    sess = load_store()["sessions"]
    now = datetime.now()
    online = []
    for s in sess:
        try:
            if (now - datetime.fromisoformat(s["last_seen"])) <= timedelta(minutes=5):
                online.append(s)
        except: pass
    if not online: st.caption("No one online.")
    for s in online:
        st.markdown(f"- **{s['name']}** ({s['role']}) — *last seen {s['last_seen']}*")


with tab6:
    if not is_admin:
        st.info("Admin only.")
    else:
        st.markdown("**Download participants (CSV)**")
        # build CSV
        import pandas as pd
        data = load_store()["participants"]
        if data:
            df = pd.DataFrame(data)[["event","name","phone","email","grade","subcat"]]
            buf = io.StringIO(); df.to_csv(buf, index=False)
            st.download_button("Download CSV", buf.getvalue().encode(), file_name="participants.csv", mime="text/csv")
        else:
            st.caption("No participants saved yet.")
        st.markdown("**Upload participants (CSV with columns: event,name,phone,email,grade,subcat)**")
        up = st.file_uploader("Upload CSV to merge/add", type=["csv"])
        if up:
            import pandas as pd
            df = pd.read_csv(up)
            added = 0
            for _, row in df.iterrows():
                evn = str(row.get("event","")).strip()
                if not evn or ekey(evn) not in EVENTS_BY_KEY: continue
                upsert_participant(evn, str(row.get("name","")), str(row.get("phone","")), str(row.get("email","")), str(row.get("grade","")), str(row.get("subcat","") or "General"))
                added += 1
            st.success(f"Merged {added} rows.")

        st.markdown("---")
        st.markdown("**Download / Upload raw store (JSON)**")
        raw = load_store()
        st.download_button("Download store JSON", json.dumps(raw, ensure_ascii=False, indent=2).encode("utf-8"), file_name="participants_store.json", mime="application/json")
        upj = st.file_uploader("Upload store JSON (overwrites)", type=["json"], key="upjson")
        if upj:
            try:
                new = json.loads(upj.read().decode("utf-8"))
                save_store(new)
                st.success("Store overwritten.")
            except Exception as e:
                st.error(f"Invalid JSON: {e}")
