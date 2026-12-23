import os, time, random, csv, io
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, send_from_directory, Response

from database import get_db, init_db, make_barcode
from forecasting import moving_average_forecast, ml_forecast, reorder_suggestion

FRONTEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'frontend')
app = Flask(__name__, static_folder=FRONTEND, static_url_path='')
import auth
auth.init_app(app)

@app.after_request
def cors(r):
    r.headers['Access-Control-Allow-Origin']  = '*'
    r.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    r.headers['Access-Control-Allow-Methods'] = 'GET,POST,PUT,DELETE,OPTIONS'
    return r

@app.route('/api/<path:p>', methods=['OPTIONS'])
def preflight(p): return jsonify({}), 200

@app.route('/')
def index(): return send_from_directory(FRONTEND, 'index.html')

# ── Helpers ───────────────────────────────────────────────────────────────────
def status(stock, rp):
    if stock <= rp * 0.6: return 'critical'
    if stock <= rp:        return 'low'
    return 'ok'

def days_left(pid, stock):
    db  = get_db()
    row = db.execute(
        "SELECT AVG(units_sold) AS a FROM sales_history "
        "WHERE product_id=? AND sale_date >= date('now','-14 days')", (pid,)
    ).fetchone()
    db.close()
    avg = row['a'] or 1.0
    return int(stock / avg) if avg > 0 else 999

def enrich(p):
    p = dict(p)
    p['status']    = status(p['in_stock'], p['reorder_pt'])
    p['days_left'] = days_left(p['id'], p['in_stock'])
    p['pct']       = round(p['in_stock'] / max(p['max_stock'], 1) * 100, 1)
    return p

def get_sales(pid):
    db   = get_db()
    rows = db.execute(
        'SELECT units_sold, sale_date FROM sales_history WHERE product_id=? ORDER BY sale_date', (pid,)
    ).fetchall()
    db.close()
    return rows

# ── Health ────────────────────────────────────────────────────────────────────
@app.route('/api/health')
def health():
    return jsonify({'status': 'ok', 'time': datetime.now().isoformat()})

# ── Suppliers ─────────────────────────────────────────────────────────────────
@app.route('/api/suppliers')
def list_suppliers():
    db   = get_db()
    rows = db.execute('SELECT * FROM suppliers ORDER BY name').fetchall()
    # Add product count for each supplier
    result = []
    for s in rows:
        s = dict(s)
        count = db.execute(
            'SELECT COUNT(*) AS c FROM products WHERE supplier=?', (s['name'],)
        ).fetchone()['c']
        s['product_count'] = count
        result.append(s)
    db.close()
    return jsonify(result)

@app.route('/api/suppliers', methods=['POST'])
def create_supplier():
    d = request.json or {}
    if not d.get('name'):
        return jsonify({'error': 'Supplier name is required'}), 400
    db = get_db()
    try:
        cur = db.execute(
            'INSERT INTO suppliers (name,contact,email,phone,lead_time,notes) VALUES (?,?,?,?,?,?)',
            (d['name'], d.get('contact',''), d.get('email',''),
             d.get('phone',''), d.get('lead_time', 3), d.get('notes',''))
        )
        db.commit()
        pid = cur.lastrowid
    except Exception as e:
        db.close()
        return jsonify({'error': str(e)}), 400
    db.close()
    return jsonify({'message': 'Supplier created', 'id': pid}), 201

@app.route('/api/suppliers/<int:sid>', methods=['PUT'])
def update_supplier(sid):
    d = request.json or {}
    allowed = ['name','contact','email','phone','lead_time','notes']
    fields  = {k: d[k] for k in d if k in allowed}
    if not fields:
        return jsonify({'error': 'No valid fields'}), 400
    db  = get_db()
    old = db.execute('SELECT name FROM suppliers WHERE id=?', (sid,)).fetchone()
    if not old:
        db.close()
        return jsonify({'error': 'Not found'}), 404
    sql = 'UPDATE suppliers SET ' + ', '.join(f'{k}=?' for k in fields) + ' WHERE id=?'
    db.execute(sql, list(fields.values()) + [sid])
    # If name changed, update products too
    if 'name' in fields and fields['name'] != old['name']:
        db.execute('UPDATE products SET supplier=? WHERE supplier=?', (fields['name'], old['name']))
    db.commit()
    db.close()
    return jsonify({'message': 'Updated'})

@app.route('/api/suppliers/<int:sid>', methods=['DELETE'])
def delete_supplier(sid):
    db = get_db()
    db.execute('DELETE FROM suppliers WHERE id=?', (sid,))
    db.commit()
    db.close()
    return jsonify({'message': 'Deleted'})

# ── Products ──────────────────────────────────────────────────────────────────
@app.route('/api/products')
def list_products():
    q        = request.args.get('q', '').lower()
    category = request.args.get('category', '')
    db       = get_db()
    ps       = db.execute('SELECT * FROM products ORDER BY name').fetchall()
    db.close()
    result = []
    for p in ps:
        e = enrich(dict(p))
        if q and q not in e['name'].lower() and q not in e['sku'].lower() and q not in e['category'].lower():
            continue
        if category and e['category'] != category:
            continue
        result.append(e)
    return jsonify(result)

@app.route('/api/products/<int:pid>')
def get_product(pid):
    db = get_db()
    p  = db.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    db.close()
    if not p: return jsonify({'error': 'Not found'}), 404
    return jsonify(enrich(dict(p)))

@app.route('/api/products', methods=['POST'])
def create_product():
    d = request.json or {}
    required = ['name','sku','category','in_stock','reorder_pt','max_stock','unit_cost']
    for f in required:
        if f not in d:
            return jsonify({'error': f'Missing field: {f}'}), 400
    # Validate unit_cost
    try:
        unit_cost = float(d['unit_cost'])
    except (ValueError, TypeError):
        return jsonify({'error': 'Unit cost must be a number'}), 400
    if unit_cost <= 0:
        return jsonify({'error': 'Unit cost must be greater than zero'}), 400
    db = get_db()
    try:
        cur = db.execute(
            'INSERT INTO products (name,sku,category,description,in_stock,reorder_pt,max_stock,unit_cost,supplier,barcode) VALUES (?,?,?,?,?,?,?,?,?,?)',
            (d['name'], d['sku'], d['category'], d.get('description',''),
             int(d['in_stock']), int(d['reorder_pt']), int(d['max_stock']),
             unit_cost, d.get('supplier',''), (d.get('barcode') or '').strip() or None)
        )
        db.commit()
        new_id = cur.lastrowid
        db.execute('UPDATE products SET barcode=? WHERE id=? AND barcode IS NULL', (make_barcode(new_id), new_id))
        db.commit()
    except Exception as e:
        db.close()
        msg = 'That barcode is already used by another product' if 'barcode' in str(e) else str(e)
        return jsonify({'error': msg}), 400
    db.close()
    return jsonify({'message': 'Created', 'id': new_id}), 201

@app.route('/api/products/<int:pid>', methods=['PUT'])
def update_product(pid):
    d       = request.json or {}
    allowed = ['name','category','description','reorder_pt','max_stock','unit_cost','supplier']
    fields  = {k: d[k] for k in d if k in allowed}
    if 'unit_cost' in fields:
        try:
            uc = float(fields['unit_cost'])
        except (ValueError, TypeError):
            return jsonify({'error': 'Unit cost must be a number'}), 400
        if uc <= 0:
            return jsonify({'error': 'Unit cost must be greater than zero'}), 400
        fields['unit_cost'] = uc
    if not fields: return jsonify({'error': 'No valid fields'}), 400
    db  = get_db()
    sql = 'UPDATE products SET ' + ', '.join(f'{k}=?' for k in fields) + ' WHERE id=?'
    db.execute(sql, list(fields.values()) + [pid])
    db.commit()
    db.close()
    return jsonify({'message': 'Updated'})

@app.route('/api/products/<int:pid>', methods=['DELETE'])
def delete_product(pid):
    db = get_db()
    db.execute('DELETE FROM products WHERE id=?', (pid,))
    db.commit()
    db.close()
    return jsonify({'message': 'Deleted'})

@app.route('/api/products/barcode/<path:code>')
def product_by_barcode(code):
    c = code.strip()
    db = get_db()
    p = db.execute('SELECT * FROM products WHERE barcode=? OR UPPER(sku)=UPPER(?)', (c, c)).fetchone()
    db.close()
    if not p: return jsonify({'error': 'No product with that barcode'}), 404
    return jsonify(enrich(dict(p)))

# ── Dummy data generation ─────────────────────────────────────────────────────
@app.route('/api/products/<int:pid>/dummy-data', methods=['POST'])
def generate_dummy_data(pid):
    d    = request.json or {}
    days = int(d.get('days', 90))
    db   = get_db()
    p    = db.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p:
        db.close()
        return jsonify({'error': 'Product not found'}), 404
    p = dict(p)

    # Estimate a realistic daily demand rate from unit cost and category
    cost  = p['unit_cost']
    cat   = p['category']
    base_rates = {'Electronics': 1.8, 'Stationery': 2.8, 'Kitchen': 1.2,
                  'Home & Office': 1.0, 'Other': 1.5}
    base  = base_rates.get(cat, 1.5)
    rate  = base * max(0.3, min(3.0, 15 / max(cost, 1)))

    # Delete existing sales history for this product
    db.execute('DELETE FROM sales_history WHERE product_id=?', (pid,))

    rows = []
    for offset in range(days, 0, -1):
        day  = datetime.now() - timedelta(days=offset)
        wday = day.weekday()
        seasonal = 1.35 if wday < 2 else (0.65 if wday >= 5 else 1.0)
        trend    = 1 + (days - offset) * 0.003
        noise    = random.gauss(0, rate * 0.35)
        units    = max(0, int(rate * seasonal * trend + noise))
        rows.append((pid, units, day.strftime('%Y-%m-%d')))

    db.executemany('INSERT INTO sales_history (product_id,units_sold,sale_date) VALUES (?,?,?)', rows)
    db.commit()

    avg = sum(r[1] for r in rows) / len(rows)
    db.close()
    return jsonify({
        'message':   f'Generated {days} days of sales data',
        'days':      days,
        'avg_daily': round(avg, 2),
        'total_units': sum(r[1] for r in rows),
    })

# ── Stock ─────────────────────────────────────────────────────────────────────
@app.route('/api/stock/update', methods=['POST'])
def stock_update():
    d    = request.json or {}
    pid  = d.get('product_id')
    qty  = d.get('quantity', 0)
    typ  = d.get('type', 'adjustment')
    note = d.get('note', '')
    date = d.get('date', datetime.now().strftime('%Y-%m-%d'))   # custom date for sales

    if not pid: return jsonify({'error': 'product_id required'}), 400

    db = get_db()
    p  = db.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p:
        db.close()
        return jsonify({'error': 'Not found'}), 404
    p = dict(p)

    if typ == 'sale':
        new_stock = max(0, p['in_stock'] - abs(qty))
        db.execute(
            'INSERT INTO sales_history (product_id,units_sold,sale_date) VALUES (?,?,?)',
            (pid, abs(qty), date)
        )
    elif typ == 'restock':
        new_stock = p['in_stock'] + abs(qty)
    else:
        new_stock = max(0, p['in_stock'] + qty)

    db.execute('UPDATE products SET in_stock=? WHERE id=?', (new_stock, pid))
    db.execute(
        'INSERT INTO stock_transactions (product_id,quantity,type,note) VALUES (?,?,?,?)',
        (pid, qty, typ, note)
    )
    db.commit()
    db.close()
    return jsonify({'message': 'Stock updated', 'new_stock': new_stock})

@app.route('/api/stock/transactions/<int:pid>')
def get_transactions(pid):
    db   = get_db()
    rows = db.execute(
        'SELECT * FROM stock_transactions WHERE product_id=? ORDER BY created_at DESC LIMIT 30',
        (pid,)
    ).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/api/stock/sales-history/<int:pid>')
def get_sales_history(pid):
    db   = get_db()
    rows = db.execute(
        'SELECT * FROM sales_history WHERE product_id=? ORDER BY sale_date DESC LIMIT 90',
        (pid,)
    ).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

# ── Forecast ──────────────────────────────────────────────────────────────────
@app.route('/api/forecast/<int:pid>')
def forecast(pid):
    method = request.args.get('method', 'ml')
    db     = get_db()
    p      = db.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
    if not p:
        db.close()
        return jsonify({'error': 'Not found'}), 404
    p = dict(p)

    sales = db.execute(
        'SELECT units_sold, sale_date FROM sales_history WHERE product_id=? ORDER BY sale_date', (pid,)
    ).fetchall()
    hist30 = db.execute(
        'SELECT units_sold, sale_date FROM sales_history WHERE product_id=? ORDER BY sale_date DESC LIMIT 30',
        (pid,)
    ).fetchall()
    db.close()

    t0  = time.time()
    res = ml_forecast(sales) if method == 'ml' else moving_average_forecast(sales)
    res['metrics']['actual_ms'] = round((time.time() - t0) * 1000, 1)
    res['reorder']    = reorder_suggestion(p['in_stock'], res)
    res['in_stock']   = p['in_stock']
    res['reorder_pt'] = p['reorder_pt']
    res['historical'] = [{'date': r['sale_date'], 'units': r['units_sold']} for r in reversed(list(hist30))]

    t0    = time.time()
    other = moving_average_forecast(sales) if method == 'ml' else ml_forecast(sales)
    other['metrics']['actual_ms'] = round((time.time() - t0) * 1000, 1)
    res['comparison'] = other

    return jsonify(res)

# ── Reorders ──────────────────────────────────────────────────────────────────
@app.route('/api/reorders')
def list_reorders():
    db   = get_db()
    rows = db.execute("""
        SELECT r.*, p.name, p.sku, p.in_stock, p.reorder_pt
        FROM reorders r JOIN products p ON r.product_id = p.id
        ORDER BY r.created_at DESC
    """).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/api/reorders', methods=['POST'])
def create_reorder():
    d = request.json or {}
    if not d.get('product_id') or not d.get('quantity'):
        return jsonify({'error': 'product_id and quantity required'}), 400
    db = get_db()
    db.execute(
        "INSERT INTO reorders (product_id,quantity,status,suggested_by,note) VALUES (?,?,'pending',?,?)",
        (d['product_id'], d['quantity'], d.get('suggested_by','user'), d.get('note',''))
    )
    db.commit()
    db.close()
    return jsonify({'message': 'Created'}), 201

@app.route('/api/reorders/<int:rid>', methods=['PUT'])
def update_reorder(rid):
    st = (request.json or {}).get('status')
    if st not in ('pending','approved','ordered','received','cancelled'):
        return jsonify({'error': 'Invalid status'}), 400
    db  = get_db()
    db.execute('UPDATE reorders SET status=? WHERE id=?', (st, rid))
    if st == 'received':
        row = db.execute('SELECT product_id, quantity FROM reorders WHERE id=?', (rid,)).fetchone()
        if row:
            db.execute('UPDATE products SET in_stock = in_stock + ? WHERE id=?',
                       (row['quantity'], row['product_id']))
            db.execute("INSERT INTO stock_transactions (product_id,quantity,type,note) VALUES (?,?,'restock','Reorder received')",
                       (row['product_id'], row['quantity']))
    db.commit()
    db.close()
    return jsonify({'message': 'Updated'})

@app.route('/api/reorders/<int:rid>', methods=['DELETE'])
def delete_reorder(rid):
    db = get_db()
    db.execute('DELETE FROM reorders WHERE id=?', (rid,))
    db.commit()
    db.close()
    return jsonify({'message': 'Deleted'})

# ── Dashboard ─────────────────────────────────────────────────────────────────
@app.route('/api/dashboard')
def dashboard():
    db       = get_db()
    products = [dict(p) for p in db.execute('SELECT * FROM products ORDER BY in_stock ASC').fetchall()]
    r_pend   = db.execute("SELECT COUNT(*) AS c FROM reorders WHERE status='pending'").fetchone()['c']
    prevented= db.execute("SELECT COUNT(*) AS c FROM reorders WHERE status IN ('received','ordered')").fetchone()['c']
    inv_val  = db.execute('SELECT SUM(in_stock*unit_cost) AS v FROM products').fetchone()['v'] or 0
    db.close()

    enriched = [enrich(p) for p in products]
    low      = [p for p in enriched if p['status'] in ('critical','low')]

    alerts = []
    for p in enriched:
        if p['status'] == 'critical':
            alerts.append({'product':p['name'],'sku':p['sku'],'level':'critical',
                           'message':f"Stock critical — {p['days_left']} days remaining"})
        elif p['status'] == 'low':
            alerts.append({'product':p['name'],'sku':p['sku'],'level':'warning',
                           'message':f"Below reorder threshold ({p['in_stock']} units)"})
        elif p['status'] == 'ok' and p['in_stock'] <= p['reorder_pt'] + 12:
            alerts.append({'product':p['name'],'sku':p['sku'],'level':'info',
                           'message':f"Approaching reorder point — {p['days_left']} days left"})

    return jsonify({
        'metrics': {
            'total_skus':          len(products),
            'low_stock_alerts':    len(low),
            'reorders_pending':    r_pend,
            'stockouts_prevented': prevented,
            'inventory_value':     round(inv_val, 2),
        },
        'alerts':      alerts[:6],
        'stock_table': enriched[:8],
        'critical':    [{'id': p['id'], 'name': p['name'], 'sku': p['sku'], 'in_stock': p['in_stock'],
                         'reorder_pt': p['reorder_pt'], 'days_left': p['days_left']}
                        for p in enriched if p['status'] == 'critical'],
    })

# ── Reports ───────────────────────────────────────────────────────────────────
@app.route('/api/reports/summary')
def report_summary():
    db = get_db()
    inv_val   = db.execute('SELECT SUM(in_stock*unit_cost) AS v FROM products').fetchone()['v'] or 0
    tot_units = db.execute('SELECT SUM(in_stock) AS t FROM products').fetchone()['t'] or 0
    top = db.execute("""
        SELECT p.name, p.sku, p.category, SUM(s.units_sold) AS total_sold
        FROM sales_history s JOIN products p ON s.product_id = p.id
        WHERE s.sale_date >= date('now','-30 days')
        GROUP BY s.product_id ORDER BY total_sold DESC LIMIT 5
    """).fetchall()
    trend = db.execute("""
        SELECT sale_date, SUM(units_sold) AS units
        FROM sales_history WHERE sale_date >= date('now','-14 days')
        GROUP BY sale_date ORDER BY sale_date
    """).fetchall()
    cats = db.execute("""
        SELECT category, COUNT(*) AS count, SUM(in_stock) AS total_stock,
               ROUND(SUM(in_stock*unit_cost),2) AS value
        FROM products GROUP BY category ORDER BY value DESC
    """).fetchall()
    low_count = db.execute(
        'SELECT COUNT(*) AS c FROM products WHERE in_stock <= reorder_pt'
    ).fetchone()['c']
    db.close()
    return jsonify({
        'inventory_value': round(inv_val, 2),
        'total_units':     tot_units,
        'low_stock_count': low_count,
        'top_products':    [dict(r) for r in top],
        'daily_trend':     [dict(r) for r in trend],
        'categories':      [dict(r) for r in cats],
    })

# ── Export CSV ────────────────────────────────────────────────────────────────
@app.route('/api/products/export')
def export_products():
    db   = get_db()
    rows = db.execute('SELECT * FROM products ORDER BY name').fetchall()
    db.close()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Name','SKU','Category','In Stock','Reorder Point',
                     'Max Stock','Unit Cost','Supplier','Description','Barcode'])
    for r in rows:
        writer.writerow([r['name'],r['sku'],r['category'],r['in_stock'],
                         r['reorder_pt'],r['max_stock'],r['unit_cost'],
                         r['supplier'],r['description'],r['barcode']])
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=smartinv_products.csv'}
    )

# ── Categories ────────────────────────────────────────────────────────────────
@app.route('/api/categories')
def list_categories():
    db   = get_db()
    rows = db.execute('SELECT DISTINCT category FROM products ORDER BY category').fetchall()
    db.close()
    return jsonify([r['category'] for r in rows])

if __name__ == '__main__':
    print()
    print('  ┌─────────────────────────────────────┐')
    print('  │   SmartInv v3.0 — SME Edition       │')
    print('  └─────────────────────────────────────┘')
    init_db()
    print('  ✓ Open http://localhost:5000 in your browser')
    print('  ✓ Press Ctrl+C to stop')
    print()
    app.run(debug=False, port=5000)
