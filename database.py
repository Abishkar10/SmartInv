import sqlite3, os, random
from datetime import datetime, timedelta

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'smartinv.db')

def get_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn

def make_barcode(pid):
    """Internal-use EAN-13: '200' + 9-digit product id + check digit."""
    body = '200' + str(pid).zfill(9)
    total = sum(int(ch) * (3 if i % 2 else 1) for i, ch in enumerate(body))
    return body + str((10 - total % 10) % 10)

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS suppliers (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            name         TEXT UNIQUE NOT NULL,
            contact      TEXT DEFAULT '',
            email        TEXT DEFAULT '',
            phone        TEXT DEFAULT '',
            lead_time    INTEGER DEFAULT 3,
            notes        TEXT DEFAULT '',
            created_at   TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS products (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            sku         TEXT UNIQUE NOT NULL,
            category    TEXT NOT NULL,
            description TEXT DEFAULT '',
            in_stock    INTEGER NOT NULL DEFAULT 0,
            reorder_pt  INTEGER NOT NULL DEFAULT 10,
            max_stock   INTEGER NOT NULL DEFAULT 100,
            unit_cost   REAL NOT NULL DEFAULT 0.0,
            supplier    TEXT DEFAULT '',
            created_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS stock_transactions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            quantity    INTEGER NOT NULL,
            type        TEXT NOT NULL CHECK(type IN ('restock','sale','adjustment')),
            note        TEXT DEFAULT '',
            created_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS sales_history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            units_sold  INTEGER NOT NULL DEFAULT 0,
            sale_date   TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reorders (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            quantity     INTEGER NOT NULL,
            status       TEXT NOT NULL DEFAULT 'pending'
                             CHECK(status IN ('pending','approved','ordered','received','cancelled')),
            suggested_by TEXT DEFAULT 'system',
            note         TEXT DEFAULT '',
            created_at   TEXT DEFAULT (datetime('now'))
        );
    """)

    # Seed suppliers
    sup_count = c.execute('SELECT COUNT(*) FROM suppliers').fetchone()[0]
    if sup_count == 0:
        suppliers = [
            ('TechSupply Ltd',  'James Harper',  'orders@techsupply.co.uk',  '020 7946 0001', 3, 'Main electronics supplier'),
            ('OfficePro UK',    'Sarah Collins', 'sales@officepro.co.uk',    '020 7946 0002', 5, 'Office and home products'),
            ('PaperGoods Co',   'Tom Ellis',     'hello@papergoods.co.uk',   '020 7946 0003', 2, 'Stationery and paper products'),
            ('HomeEssentials',  'Lisa Grant',    'orders@homeessentials.co.uk','020 7946 0004',4, 'Kitchen and home goods'),
        ]
        c.executemany(
            'INSERT INTO suppliers (name,contact,email,phone,lead_time,notes) VALUES (?,?,?,?,?,?)',
            suppliers
        )
        conn.commit()

    # Seed products
    prod_count = c.execute('SELECT COUNT(*) FROM products').fetchone()[0]
    if prod_count == 0:
        products = [
            ('Wireless Headphones','EL-0041','Electronics','Over-ear noise cancelling',  12,15, 80,29.99,'TechSupply Ltd'),
            ('USB-C Hub',          'EL-0088','Electronics','7-port USB-C hub',           47,20,100,14.50,'TechSupply Ltd'),
            ('Desk Lamp',          'HM-0012','Home & Office','LED adjustable desk lamp',  8,10, 60,18.00,'OfficePro UK'),
            ('Notebook Set',       'ST-0033','Stationery', 'A5 lined notebooks x3',      63,25,120, 4.99,'PaperGoods Co'),
            ('Coffee Maker',       'KT-0007','Kitchen',    '12-cup drip coffee machine',  3, 8, 40,44.99,'HomeEssentials'),
            ('Mechanical Keyboard','EL-0059','Electronics','TKL mechanical keyboard',     30,15, 80,59.99,'TechSupply Ltd'),
            ('Monitor Stand',      'HM-0028','Home & Office','Adjustable monitor riser',  19,12, 50,22.00,'OfficePro UK'),
            ('Wireless Mouse',     'EL-0102','Electronics','Ergonomic wireless mouse',    55,20,100,12.99,'TechSupply Ltd'),
            ('Desk Organiser',     'ST-0041','Stationery', '5-compartment desk tidy',     34,15, 80, 8.50,'PaperGoods Co'),
            ('Water Bottle',       'KT-0019','Kitchen',    '1L insulated steel bottle',   71,20,120, 9.99,'HomeEssentials'),
        ]
        c.executemany(
            'INSERT INTO products (name,sku,category,description,in_stock,reorder_pt,max_stock,unit_cost,supplier) VALUES (?,?,?,?,?,?,?,?,?)',
            products
        )
        conn.commit()

        # Seed 90 days sales history
        random.seed(42)
        ids   = [r[0] for r in c.execute('SELECT id FROM products').fetchall()]
        rates = {1:2.4,2:1.1,3:1.8,4:3.2,5:0.9,6:1.5,7:0.7,8:2.0,9:1.3,10:0.6}
        rows  = []
        for pid in ids:
            rate = rates.get(pid, 1.0)
            for offset in range(90, 0, -1):
                day  = datetime.now() - timedelta(days=offset)
                wday = day.weekday()
                seasonal = 1.35 if wday < 2 else (0.65 if wday >= 5 else 1.0)
                trend    = 1 + (90 - offset) * 0.003
                units    = max(0, int(random.gauss(rate * seasonal * trend, rate * 0.35)))
                rows.append((pid, units, day.strftime('%Y-%m-%d')))
        c.executemany('INSERT INTO sales_history (product_id,units_sold,sale_date) VALUES (?,?,?)', rows)

        # Seed reorders
        c.executemany(
            'INSERT INTO reorders (product_id,quantity,status,suggested_by) VALUES (?,?,?,?)',
            [(1,72,'pending','system'),(3,54,'pending','system'),(5,27,'pending','system'),
             (2,33,'approved','system'),(6,45,'ordered','user')]
        )
        conn.commit()
        print('  ✓ Database seeded')

    # Barcodes: add the column, a unique index, and give EVERY product a barcode
    cols = [r[1] for r in c.execute('PRAGMA table_info(products)').fetchall()]
    if 'barcode' not in cols:
        c.execute('ALTER TABLE products ADD COLUMN barcode TEXT')
    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_products_barcode ON products(barcode)')
    for r in c.execute("SELECT id FROM products WHERE barcode IS NULL OR barcode=''").fetchall():
        c.execute('UPDATE products SET barcode=? WHERE id=?', (make_barcode(r[0]), r[0]))
    conn.commit()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
            password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'staff' CHECK(role IN ('admin','staff')),
            verified INTEGER NOT NULL DEFAULT 0, code_hash TEXT, code_expires TEXT, code_tries INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')));
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_email TEXT, action TEXT NOT NULL, detail TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now')));
    """)
    conn.commit()
    conn.close()
