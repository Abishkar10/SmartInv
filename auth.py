"""SmartInv authentication: registration with an e-mail verification code, login, admin/staff roles and an audit log."""
import os, re, json, time, hmac, hashlib, secrets, smtplib, ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from flask import request, session, jsonify, g
from werkzeug.security import generate_password_hash, check_password_hash
from database import get_db, DB_PATH

DATA = os.path.dirname(DB_PATH)
FAILS, SENT, _KEY = {}, {}, ''
PUBLIC = {'/api/health', '/api/auth/register', '/api/auth/verify', '/api/auth/resend', '/api/auth/login', '/api/auth/logout', '/api/auth/me'}
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
LABELS = [(r'^/api/products/\d+/dummy-data$', 'Generated dummy data'), (r'^/api/products/\d+$', '{} product'), (r'^/api/products$', 'Added product'),
          (r'^/api/stock/update$', 'Stock update'), (r'^/api/suppliers', '{} supplier'), (r'^/api/reorders', '{} reorder')]
VERB = {'POST': 'Added', 'PUT': 'Edited', 'DELETE': 'Deleted'}

def _secret():
    p = os.path.join(DATA, 'secret.key'); os.makedirs(DATA, exist_ok=True)
    if not os.path.exists(p): open(p, 'w').write(secrets.token_hex(32))
    return open(p).read().strip()

def _h(email, code): return hashlib.sha256(f'{email}:{code}:{_KEY}'.encode()).hexdigest()

def _dev_log(to, subject, body):
    print(f'\n  === E-MAIL NOT SENT (SMTP not set up, so it is shown here instead) ===\n  To: {to}\n  {subject}\n  {body}\n')
    with open(os.path.join(DATA, 'outbox.log'), 'a', encoding='utf-8') as f: f.write(f'{datetime.now():%Y-%m-%d %H:%M:%S} | {to} | {subject} | {body}\n')

def send_email(to, subject, body):
    cfg = {k: os.environ.get('SMTP_' + k.upper()) for k in ('host', 'port', 'user', 'password', 'from')}
    try: cfg.update({k: v for k, v in json.load(open(os.path.join(DATA, 'email_config.json'))).items() if v})
    except Exception: pass
    if not (cfg.get('host') and cfg.get('user') and cfg.get('password')):
        _dev_log(to, subject, body); return {'dev_mode': True}
    try:
        m = EmailMessage(); m['From'] = cfg.get('from') or cfg['user']; m['To'] = to; m['Subject'] = subject; m.set_content(body)
        port = int(cfg.get('port') or 587)
        if port == 465: s = smtplib.SMTP_SSL(cfg['host'], port, timeout=10)
        else: s = smtplib.SMTP(cfg['host'], port, timeout=10); s.starttls(context=ssl.create_default_context())
        s.login(cfg['user'], cfg['password']); s.send_message(m); s.quit(); return {'dev_mode': False}
    except Exception as e:
        print('  E-mail sending failed:', e); _dev_log(to, subject, body); return {'dev_mode': True, 'email_error': str(e)}

def init_app(app):
    global _KEY
    _KEY = _secret(); app.secret_key = _KEY
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', PERMANENT_SESSION_LIFETIME=timedelta(hours=12))

    def audit(email, action, detail=''):
        try:
            db = get_db(); db.execute('INSERT INTO audit_log (user_email,action,detail) VALUES (?,?,?)', (email, action, detail[:300])); db.commit(); db.close()
        except Exception: pass

    def me_json(u): return {'id': u['id'], 'email': u['email'], 'name': u['name'], 'role': u['role']}
    def login_user(u): session.clear(); session['uid'] = u['id']; session.permanent = True

    def issue_code(db, email):
        code = f'{secrets.randbelow(10**6):06d}'
        db.execute('UPDATE users SET code_hash=?, code_expires=?, code_tries=0 WHERE email=?', (_h(email, code), (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(), email)); db.commit()
        return send_email(email, 'Your SmartInv verification code', f'Your SmartInv verification code is {code}. It expires in 15 minutes.')

    @app.before_request
    def guard():
        g.user = None
        if not request.path.startswith('/api/') or request.method == 'OPTIONS': return
        uid = session.get('uid')
        if uid:
            db = get_db(); g.user = db.execute('SELECT * FROM users WHERE id=? AND verified=1', (uid,)).fetchone(); db.close()
            if not g.user: session.clear()
        if request.path in PUBLIC: return
        if not g.user: return jsonify({'error': 'Please log in'}), 401
        if (request.method == 'DELETE' or request.path.startswith(('/api/users', '/api/audit'))) and g.user['role'] != 'admin':
            return jsonify({'error': 'Only admins can do that'}), 403

    @app.after_request
    def log_changes(resp):
        try:
            if g.get('user') and request.method in VERB and not request.path.startswith(('/api/auth', '/api/users')) and resp.status_code < 400:
                label = next((l.format(VERB[request.method]) for p, l in LABELS if re.match(p, request.path)), request.method + ' ' + request.path)
                body = {k: v for k, v in (request.get_json(silent=True) or {}).items() if k not in ('password', 'code')}
                audit(g.user['email'], label, request.path + ' ' + json.dumps(body, default=str))
        except Exception: pass
        return resp

    @app.route('/api/auth/register', methods=['POST'])
    def register():
        d = request.get_json(silent=True) or {}
        email = (d.get('email') or '').strip().lower(); name = (d.get('name') or '').strip(); pw = d.get('password') or ''
        if not EMAIL.match(email): return jsonify({'error': 'Enter a valid email address'}), 400
        if not name: return jsonify({'error': 'Enter your name'}), 400
        if len(pw) < 8: return jsonify({'error': 'Password must be at least 8 characters'}), 400
        db = get_db(); u = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if u and u['verified']: db.close(); return jsonify({'error': 'An account with this email already exists - log in instead'}), 409
        if u: db.execute('UPDATE users SET name=?, password_hash=? WHERE id=?', (name, generate_password_hash(pw), u['id']))
        else:
            first = db.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
            db.execute('INSERT INTO users (email,name,password_hash,role) VALUES (?,?,?,?)', (email, name, generate_password_hash(pw), 'admin' if first else 'staff'))
        db.commit(); res = issue_code(db, email); db.close(); audit(email, 'Registered')
        return jsonify({'message': 'Code sent', **res})

    @app.route('/api/auth/verify', methods=['POST'])
    def verify():
        d = request.get_json(silent=True) or {}; email = (d.get('email') or '').strip().lower(); code = str(d.get('code') or '').strip()
        db = get_db(); u = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if not u or not u['code_hash']: db.close(); return jsonify({'error': 'No pending verification - request a new code'}), 400
        if u['code_tries'] >= 5 or datetime.fromisoformat(u['code_expires']) < datetime.now(timezone.utc):
            db.close(); return jsonify({'error': 'That code has expired or was tried too many times - request a new one'}), 400
        if not hmac.compare_digest(u['code_hash'], _h(email, code)):
            db.execute('UPDATE users SET code_tries=code_tries+1 WHERE id=?', (u['id'],)); db.commit(); db.close(); return jsonify({'error': 'Wrong code'}), 400
        db.execute('UPDATE users SET verified=1, code_hash=NULL, code_expires=NULL, code_tries=0 WHERE id=?', (u['id'],)); db.commit()
        u = db.execute('SELECT * FROM users WHERE id=?', (u['id'],)).fetchone(); db.close()
        login_user(u); audit(email, 'Verified e-mail and logged in'); return jsonify({'user': me_json(u)})

    @app.route('/api/auth/resend', methods=['POST'])
    def resend():
        email = ((request.get_json(silent=True) or {}).get('email') or '').strip().lower()
        if time.time() - SENT.get(email, 0) < 30: return jsonify({'error': 'Please wait 30 seconds before asking for another code'}), 429
        SENT[email] = time.time(); db = get_db(); u = db.execute('SELECT * FROM users WHERE email=? AND verified=0', (email,)).fetchone()
        res = issue_code(db, email) if u else {}; db.close(); return jsonify({'message': 'If that account is waiting for verification, a new code was sent', **res})

    @app.route('/api/auth/login', methods=['POST'])
    def login():
        d = request.get_json(silent=True) or {}; email = (d.get('email') or '').strip().lower(); key = email + '|' + (request.remote_addr or '')
        recent = [t for t in FAILS.get(key, []) if time.time() - t < 600]
        if len(recent) >= 5: return jsonify({'error': 'Too many failed attempts - try again in 10 minutes'}), 429
        db = get_db(); u = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if not u or not check_password_hash(u['password_hash'], d.get('password') or ''):
            FAILS[key] = recent + [time.time()]; db.close(); audit(email, 'Failed login'); return jsonify({'error': 'Wrong email or password'}), 401
        if not u['verified']:
            res = issue_code(db, email); db.close(); return jsonify({'error': 'Please verify your email first.', 'needs_verification': True, **res}), 403
        db.close(); FAILS.pop(key, None); login_user(u); audit(email, 'Logged in'); return jsonify({'user': me_json(u)})

    @app.route('/api/auth/logout', methods=['POST'])
    def logout():
        if g.get('user'): audit(g.user['email'], 'Logged out')
        session.clear(); return jsonify({'message': 'Logged out'})

    @app.route('/api/auth/me')
    def me():
        return (jsonify({'user': me_json(g.user)}) if g.user else (jsonify({'error': 'Not logged in'}), 401))

    @app.route('/api/users')
    def users():
        db = get_db(); rows = [dict(r) for r in db.execute('SELECT id,email,name,role,verified,created_at FROM users ORDER BY id')]; db.close(); return jsonify(rows)

    @app.route('/api/users/<int:uid>', methods=['PUT'])
    def set_role(uid):
        role = (request.get_json(silent=True) or {}).get('role')
        if role not in ('admin', 'staff'): return jsonify({'error': 'Role must be admin or staff'}), 400
        db = get_db(); u = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
        if not u: db.close(); return jsonify({'error': 'Not found'}), 404
        if u['role'] == 'admin' and role == 'staff' and db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND verified=1").fetchone()[0] <= 1:
            db.close(); return jsonify({'error': 'There must be at least one admin'}), 400
        db.execute('UPDATE users SET role=? WHERE id=?', (role, uid)); db.commit(); db.close()
        audit(g.user['email'], 'Changed role', f"{u['email']} -> {role}"); return jsonify({'message': 'Updated'})

    @app.route('/api/audit')
    def audit_log():
        db = get_db(); rows = [dict(r) for r in db.execute('SELECT * FROM audit_log ORDER BY id DESC LIMIT 200')]; db.close(); return jsonify(rows)
