CREATE TABLE IF NOT EXISTS patients (
    id TEXT PRIMARY KEY,
    display_name TEXT,
    age INTEGER,
    sex TEXT
);
CREATE TABLE IF NOT EXISTS admissions (
    id TEXT PRIMARY KEY,
    patient_id TEXT,
    seq INTEGER,
    ward TEXT,
    reason TEXT,
    admitted_at TEXT,
    discharged_at TEXT
);
CREATE TABLE IF NOT EXISTS drugs (
    name TEXT PRIMARY KEY,
    generic TEXT,
    drug_class TEXT,
    is_local_brand INTEGER
);
CREATE TABLE IF NOT EXISTS home_meds (
    admission_id TEXT,
    drug TEXT,
    dose TEXT,
    route TEXT,
    freq TEXT
);
CREATE TABLE IF NOT EXISTS inpatient_orders (
    admission_id TEXT,
    drug TEXT,
    dose TEXT,
    route TEXT,
    freq TEXT,
    started_at TEXT
);
CREATE TABLE IF NOT EXISTS allergies (
    patient_id TEXT,
    substance TEXT,
    reaction TEXT,
    recorded_in TEXT
);
CREATE TABLE IF NOT EXISTS labs (
    admission_id TEXT,
    test TEXT,
    value REAL,
    unit TEXT,
    taken_at TEXT
);
CREATE TABLE IF NOT EXISTS procedures (
    admission_id TEXT,
    code TEXT,
    description TEXT
);
CREATE TABLE IF NOT EXISTS notes (
    admission_id TEXT,
    author_role TEXT,
    kind TEXT,
    text TEXT
);
