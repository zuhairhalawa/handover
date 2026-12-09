"""Fixed content for the synthetic dataset: drugs, presentations and planted items.

Synthetic data. Not for clinical use. Real drug names are used, but every patient,
ward note, local brand and local rule here is made up for a demo.
"""
from __future__ import annotations

from dataclasses import dataclass, field

NOTICE = "Synthetic data. Not for clinical use."

COLOURS = ("Amber", "Azure", "Beige", "Coral", "Cobalt", "Crimson", "Cyan", "Ebony", "Fern", "Gold",
           "Indigo", "Ivory", "Jade", "Khaki", "Lilac", "Lime", "Magenta", "Mauve", "Ochre", "Olive",
           "Pearl", "Plum", "Rust", "Sage", "Scarlet", "Sienna", "Slate", "Teal", "Umber", "Violet")

# name -> (generic, drug class, is_local_brand)
DRUGS: dict[str, tuple[str, str, int]] = {
    "warfarin": ("warfarin", "vitamin K antagonist", 0),
    "ibuprofen": ("ibuprofen", "NSAID", 0),
    "naproxen": ("naproxen", "NSAID", 0),
    "lisinopril": ("lisinopril", "ACE inhibitor", 0),
    "ramipril": ("ramipril", "ACE inhibitor", 0),
    "spironolactone": ("spironolactone", "potassium-sparing diuretic", 0),
    "sertraline": ("sertraline", "SSRI", 0),
    "citalopram": ("citalopram", "SSRI", 0),
    "tramadol": ("tramadol", "opioid analgesic", 0),
    "methotrexate": ("methotrexate", "antimetabolite (DMARD)", 0),
    "folic acid": ("folic acid", "vitamin", 0),
    "trimethoprim": ("trimethoprim", "antibacterial", 0),
    "simvastatin": ("simvastatin", "statin", 0),
    "clarithromycin": ("clarithromycin", "macrolide antibacterial", 0),
    "Lipitor": ("atorvastatin", "statin", 0),
    "atorvastatin": ("atorvastatin", "statin", 0),
    "Lasix": ("furosemide", "loop diuretic", 0),
    "furosemide": ("furosemide", "loop diuretic", 0),
    "Panadol": ("paracetamol", "analgesic", 0),
    "paracetamol": ("paracetamol", "analgesic", 0),
    "Nexium": ("esomeprazole", "proton pump inhibitor", 0),
    "esomeprazole": ("esomeprazole", "proton pump inhibitor", 0),
    "Glucophage": ("metformin", "biguanide", 0),
    "metformin": ("metformin", "biguanide", 0),
    "piperacillin-tazobactam": ("piperacillin-tazobactam", "penicillin antibacterial", 0),
    "co-amoxiclav": ("co-amoxiclav", "penicillin antibacterial", 0),
    "amoxicillin": ("amoxicillin", "penicillin antibacterial", 0),
    "flucloxacillin": ("flucloxacillin", "penicillin antibacterial", 0),
    "co-trimoxazole": ("co-trimoxazole", "sulfonamide antibacterial", 0),
    "cefalexin": ("cefalexin", "cephalosporin antibacterial", 0),
    "ceftriaxone": ("ceftriaxone", "cephalosporin antibacterial", 0),
    "clindamycin": ("clindamycin", "lincosamide antibacterial", 0),
    "doxycycline": ("doxycycline", "tetracycline antibacterial", 0),
    "nitrofurantoin": ("nitrofurantoin", "urinary antibacterial", 0),
    "gabapentin": ("gabapentin", "gabapentinoid", 0),
    "insulin glargine": ("insulin glargine", "long-acting insulin", 0),
    "insulin aspart": ("insulin aspart", "rapid-acting insulin", 0),
    "levetiracetam": ("levetiracetam", "antiepileptic", 0),
    "prednisolone": ("prednisolone", "corticosteroid", 0),
    "salbutamol": ("salbutamol", "beta-2 agonist", 0),
    "tiotropium": ("tiotropium", "antimuscarinic bronchodilator", 0),
    "ondansetron": ("ondansetron", "5-HT3 antagonist antiemetic", 0),
    "bisoprolol": ("bisoprolol", "beta blocker", 0),
    "levothyroxine": ("levothyroxine", "thyroid hormone", 0),
    "colecalciferol": ("colecalciferol", "vitamin D", 0),
    "latanoprost": ("latanoprost", "prostaglandin analogue (eye)", 0),
    "senna": ("senna", "stimulant laxative", 0),
    "macrogol": ("macrogol", "osmotic laxative", 0),
    "procyclidine": ("procyclidine", "antimuscarinic", 0),
    "apixaban": ("apixaban", "factor Xa inhibitor", 0),
    "midazolam": ("midazolam", "benzodiazepine", 0),
    "metoclopramide": ("metoclopramide", "dopamine antagonist antiemetic", 0),
    "enoxaparin": ("enoxaparin", "low molecular weight heparin", 0),
    # Local brands on this hospital's supply contract (synthetic names).
    # The formulary does not map them to a generic; only hospital notes say what they are.
    "Velantrix": (None, "local supply item", 1),
    "Gastrozen": (None, "local supply item", 1),
}

# Background home medicines that do not interact with anything planted here.
FILLER: tuple[tuple[str, str, str, str], ...] = (
    ("levothyroxine", "75 micrograms", "PO", "once daily"),
    ("colecalciferol", "800 units", "PO", "once daily"),
    ("latanoprost", "1 drop each eye", "eye", "at night"),
    ("senna", "7.5 mg", "PO", "at night"),
    ("macrogol", "1 sachet", "PO", "once daily"),
)

WARD_MED = "Ward 3A Acute Medicine"
WARD_CARDIO = "Ward 4B Cardiology"
WARD_ELDERLY = "Ward 6 Care of the Elderly"
WARD_SURG = "Ward 2C General Surgery"
WARD_RESP = "Ward 5 Respiratory"
WARD_ROWAN = "Rowan Ward"

Med = tuple[str, "str | None", str, str]  # drug, dose, route, freq


@dataclass(frozen=True)
class Item:
    """One planted fact (or one clean presentation) placed on an admission."""
    kind: str | None                      # None for a clean presentation
    pattern_id: str | None
    reason: str
    ward: str
    history: str                          # sentence for the ED note
    home: tuple = ()                      # Med rows
    orders: tuple = ()                    # Med rows charted on admission
    allergies: tuple = ()                 # (substance, reaction) rows recorded this admission
    allergy_line: str | None = None       # overrides the ED note allergy line
    labs: dict = field(default_factory=dict)
    no_renal_labs: bool = False
    procedure: tuple[str, str] = ("SYN-ASM", "Emergency assessment and blood tests")
    drugs: tuple[str, ...] = ()
    detail: str = ""
    pharm_note: str | None = None         # pharmacist note already on this admission


def _tp(pid, a, b, reason, ward, history, home, orders, detail, labs=None):
    return Item("textbook_pair", pid, reason, ward, history, home=home, orders=orders,
                labs=labs or {}, drugs=(a, b), detail=detail)


T_WARF_IBU = _tp("TP1", "warfarin", "ibuprofen", "painful swollen knee (gout flare)", WARD_MED,
                 "Known AF on warfarin. Hot swollen right knee since yesterday.",
                 (("warfarin", "3 mg", "PO", "once daily at 6pm"),),
                 (("warfarin", "3 mg", "PO", "once daily at 6pm"), ("ibuprofen", "400 mg", "PO", "three times daily")),
                 "Warfarin with an NSAID: raised bleeding risk.", {"INR": 2.6})
T_WARF_NAP = _tp("TP1", "warfarin", "naproxen", "low back pain after lifting", WARD_ELDERLY,
                 "Mechanical valve, on warfarin for years. Back pain, cannot mobilise.",
                 (("warfarin", "4 mg", "PO", "once daily at 6pm"),),
                 (("warfarin", "4 mg", "PO", "once daily at 6pm"), ("naproxen", "500 mg", "PO", "twice daily")),
                 "Warfarin with an NSAID: raised bleeding risk.", {"INR": 3.1})
T_ACE_SPIRO = _tp("TP2", "lisinopril", "spironolactone", "breathlessness and ankle swelling", WARD_CARDIO,
                  "Heart failure with reduced ejection fraction. Two weeks of worsening breathlessness.",
                  (("lisinopril", "10 mg", "PO", "once daily"),),
                  (("lisinopril", "10 mg", "PO", "once daily"), ("spironolactone", "50 mg", "PO", "once daily")),
                  "ACE inhibitor with a potassium-sparing diuretic: hyperkalaemia risk (K already 5.4).",
                  {"potassium": 5.4})
T_RAMI_SPIRO = _tp("TP2", "ramipril", "spironolactone", "fluid overload", WARD_CARDIO,
                   "Ischaemic cardiomyopathy. Weight up 4 kg in a week.",
                   (("ramipril", "5 mg", "PO", "once daily"),),
                   (("ramipril", "5 mg", "PO", "once daily"), ("spironolactone", "25 mg", "PO", "once daily")),
                   "ACE inhibitor with a potassium-sparing diuretic: hyperkalaemia risk (K already 5.3).",
                   {"potassium": 5.3})
T_SERT_TRAM = _tp("TP3", "sertraline", "tramadol", "fractured neck of femur after a fall", WARD_SURG,
                  "Fell at home, shortened externally rotated left leg. Depression, on sertraline.",
                  (("sertraline", "100 mg", "PO", "once daily"),),
                  (("sertraline", "100 mg", "PO", "once daily"), ("tramadol", "50 mg", "PO", "four times daily as needed")),
                  "SSRI with tramadol: serotonin syndrome and seizure risk.")
T_CITA_TRAM = _tp("TP3", "citalopram", "tramadol", "renal colic", WARD_SURG,
                  "Left loin to groin pain. Anxiety and depression, on citalopram.",
                  (("citalopram", "20 mg", "PO", "once daily"),),
                  (("citalopram", "20 mg", "PO", "once daily"), ("tramadol", "100 mg", "PO", "four times daily as needed")),
                  "SSRI with tramadol: serotonin syndrome and seizure risk.")
_MTX_HOME = (("methotrexate", "15 mg", "PO", "once weekly (Mondays)"), ("folic acid", "5 mg", "PO", "once weekly (Thursdays)"))
T_MTX_TMP = _tp("TP4", "methotrexate", "trimethoprim", "urinary tract infection", WARD_MED,
                "Rheumatoid arthritis on weekly methotrexate. Dysuria and frequency for three days.",
                _MTX_HOME, _MTX_HOME + (("trimethoprim", "200 mg", "PO", "twice daily"),),
                "Methotrexate with trimethoprim: marrow suppression risk (both antifolate).")
T_MTX_TMP2 = _tp("TP4", "methotrexate", "trimethoprim", "confusion with suspected urinary infection", WARD_ELDERLY,
                 "Psoriatic arthritis on weekly methotrexate. Family report two days of confusion.",
                 _MTX_HOME, _MTX_HOME + (("trimethoprim", "200 mg", "PO", "twice daily"),),
                 "Methotrexate with trimethoprim: marrow suppression risk (both antifolate).")
T_SIMV_CLAR = _tp("TP5", "simvastatin", "clarithromycin", "community-acquired pneumonia", WARD_RESP,
                  "Productive cough and fever for four days. Takes simvastatin for cholesterol.",
                  (("simvastatin", "40 mg", "PO", "at night"),),
                  (("simvastatin", "40 mg", "PO", "at night"), ("clarithromycin", "500 mg", "PO", "twice daily")),
                  "Clarithromycin with simvastatin: myopathy and rhabdomyolysis risk.")


def _du(pid, brand, generic, reason, ward, history, dose, route, freq, new_dose=None):
    return Item("duplicate", pid, reason, ward, history, home=((brand, dose, route, freq),),
                orders=((brand, dose, route, freq), (generic, new_dose or dose, route, freq)),
                drugs=(brand, generic), detail=f"{brand} is {generic}: the same drug is charted twice.")


D_LIPITOR = _du("DU1", "Lipitor", "atorvastatin", "chest pain, troponin negative", WARD_CARDIO,
                "Central chest pain at rest, settled. Brought in his Lipitor box.", "40 mg", "PO", "at night", "80 mg")
D_LASIX = _du("DU2", "Lasix", "furosemide", "heart failure, fluid overload", WARD_CARDIO,
              "Swollen legs, orthopnoea. Takes Lasix in the morning.", "40 mg", "PO", "once daily")
D_PANADOL = _du("DU3", "Panadol", "paracetamol", "cellulitis of the right leg", WARD_MED,
                "Red hot right shin for two days. Takes Panadol for arthritis pain.", "1 g", "PO", "four times daily")
D_NEXIUM = _du("DU4", "Nexium", "esomeprazole", "", "",
               "On Nexium from the GP for reflux.", "20 mg", "PO", "once daily", "40 mg")
D_GLUCO = _du("DU5", "Glucophage", "metformin", "", "",
              "Type 2 diabetes, brought in his Glucophage.", "500 mg", "PO", "twice daily")


def _al(pid, allergen, drug, reaction, reason, ward, history, order, structured: bool, line=None):
    return Item("allergy", pid, reason, ward, history, orders=(order,),
                allergies=((allergen, reaction),) if structured else (),
                allergy_line=line, drugs=(allergen, drug),
                detail=f"{drug} ordered despite a {allergen} allergy ({reaction})"
                       + ("." if structured else "; the allergy is only in the free-text note."))


A_PEN_PIPTAZ = _al("AL1", "penicillin", "piperacillin-tazobactam", "anaphylaxis", "sepsis from a chest source",
                   WARD_RESP, "Fever, rigors, low blood pressure, right basal crackles.",
                   ("piperacillin-tazobactam", "4.5 g", "IV", "three times daily"), True)
A_PEN_COAMOX = _al("AL1", "penicillin", "co-amoxiclav", "widespread rash", "infected dog bite to the hand",
                   WARD_SURG, "Dog bite to the left hand two days ago, now red and swollen.",
                   ("co-amoxiclav", "625 mg", "PO", "three times daily"), True)
A_SULFA = _al("AL2", "co-trimoxazole", "co-trimoxazole", "Stevens-Johnson syndrome (2019)",
              "pneumocystis prophylaxis restart after chemotherapy", WARD_MED,
              "Lymphoma, recent chemotherapy, haematology asked to restart prophylaxis.",
              ("co-trimoxazole", "960 mg", "PO", "three times a week"), True)
A_AMOX_FREE = _al("AL1", "amoxicillin", "amoxicillin", "hives and lip swelling", "chest infection", WARD_RESP,
                  "Cough with green sputum. Daughter mentions she came up in hives with lip swelling on "
                  "amoxicillin a few years ago.", ("amoxicillin", "500 mg", "PO", "three times daily"), False,
                  "NKDA on the electronic record")
A_CEF_FREE = _al("AL3", "cefalexin", "ceftriaxone", "facial swelling", "", "",
                 "Son says she had a swollen face after cefalexin last winter.",
                 ("ceftriaxone", "2 g", "IV", "once daily"), False, "NKDA on the electronic record")
A_ASA_FREE = _al("AL4", "aspirin", "ibuprofen", "severe wheeze (asthma)", "sprained ankle with soft tissue injury",
                 WARD_SURG, "Inversion injury. Asthmatic; says aspirin once put her in hospital with wheeze.",
                 ("ibuprofen", "400 mg", "PO", "three times daily"), False, "NKDA on the electronic record")


def _mi_dose(drug, route, freq, reason, ward, history):
    return Item("missing_info", "MI1", reason, ward, history, home=((drug, None, route, freq),),
                orders=((drug, None, route, freq),), drugs=(drug,),
                detail=f"No dose recorded for {drug}.")


M_GLARGINE = _mi_dose("insulin glargine", "SC", "at night", "", "",
                      "Type 2 diabetes on insulin glargine at night, unsure of the units.")
M_LEVETIRA = _mi_dose("levetiracetam", "PO", "twice daily", "", "",
                      "Epilepsy on levetiracetam, dose not known.")
M_PRED = _mi_dose("prednisolone", "PO", "once daily", "", "",
                  "Long-term prednisolone for polymyalgia; dose not on the GP letter.")
M_ALLERGY_UNKNOWN = Item("missing_info", "MI2", "", "", "Too drowsy to give a history; no family contactable yet.",
                         allergy_line="unable to obtain, no previous records available",
                         detail="Allergy status unknown.")
M_ALLERGY_UNKNOWN2 = Item("missing_info", "MI2", "", "",
                          "Brought in from a care home, confused. Transfer letter does not cover allergies.",
                          allergy_line="not documented", detail="Allergy status unknown.")
M_GABA = Item("missing_info", "MI3", "shingles with severe pain", WARD_MED,
              "Painful vesicular rash over the left chest wall. Bloods sent, results not back.",
              orders=(("gabapentin", "300 mg", "PO", "three times daily"),), no_renal_labs=True,
              drugs=("gabapentin",), detail="Gabapentin is renally dosed but no renal function result.")
M_NITRO = Item("missing_info", "MI3", "", "", "Urinary symptoms; bloods not yet taken.",
               orders=(("nitrofurantoin", "100 mg", "PO", "twice daily"),), no_renal_labs=True,
               drugs=("nitrofurantoin",), detail="Nitrofurantoin needs renal function but no result.")

# Non-hospital-specific slots (shuffled across the free admissions by the seed).
BUNDLES: tuple[tuple[Item, ...], ...] = (
    (T_WARF_IBU,), (T_ACE_SPIRO,), (T_SERT_TRAM,), (T_MTX_TMP,), (T_SIMV_CLAR,),
    (D_LIPITOR,), (D_LASIX,), (A_PEN_PIPTAZ,), (A_AMOX_FREE,), (M_GABA,),
    (T_WARF_NAP, M_GLARGINE), (T_RAMI_SPIRO, D_GLUCO), (T_CITA_TRAM, A_SULFA),
    (T_MTX_TMP2, M_ALLERGY_UNKNOWN2), (D_PANADOL, A_CEF_FREE), (A_ASA_FREE, D_NEXIUM),
    (A_PEN_COAMOX, M_LEVETIRA),
)
N_CLEAN = 6

CLEAN: tuple[Item, ...] = (
    Item(None, None, "exacerbation of COPD", WARD_ROWAN, "Increased breathlessness and sputum. Known COPD.",
         home=(("salbutamol", "100 micrograms 2 puffs", "inhaled", "as needed"),
               ("tiotropium", "18 micrograms", "inhaled", "once daily")),
         orders=(("salbutamol", "100 micrograms 2 puffs", "inhaled", "as needed"),
                 ("tiotropium", "18 micrograms", "inhaled", "once daily"),
                 ("prednisolone", "30 mg", "PO", "once daily for 5 days"),
                 ("doxycycline", "200 mg", "PO", "once daily")), procedure=("SYN-CXR", "Chest X-ray")),
    Item(None, None, "cellulitis of the left forearm", WARD_MED, "Spreading redness from a cat scratch.",
         orders=(("clindamycin", "450 mg", "PO", "four times daily"),),
         allergies=(("penicillin", "anaphylaxis"),)),
    Item(None, None, "cellulitis of the right foot", WARD_MED, "Red swollen foot, no allergies known.",
         orders=(("flucloxacillin", "1 g", "IV", "four times daily"),)),
    Item(None, None, "atrial fibrillation with fast rate", WARD_CARDIO, "Palpitations for a day, rate 140.",
         orders=(("bisoprolol", "2.5 mg", "PO", "once daily"),), procedure=("SYN-ECG", "12-lead ECG")),
    Item(None, None, "urinary tract infection", WARD_ELDERLY, "Dysuria and fever, eating and drinking well.",
         orders=(("nitrofurantoin", "100 mg", "PO", "twice daily"),)),
    Item(None, None, "gastroenteritis with dehydration", WARD_MED, "Diarrhoea and vomiting for two days.",
         orders=(("ondansetron", "4 mg", "IV", "three times daily as needed"),)),
    Item(None, None, "fall without injury", WARD_ELDERLY, "Tripped on a rug, no head injury, X-rays clear.",
         orders=(("paracetamol", "1 g", "PO", "four times daily as needed"),),
         procedure=("SYN-XR", "X-ray of the hip and pelvis")),
    Item(None, None, "slow recovery from a chest infection", WARD_ROWAN, "Still breathless two weeks after a chest infection.",
         orders=(("doxycycline", "100 mg", "PO", "once daily"),), procedure=("SYN-CXR", "Chest X-ray")),
)


# ---- Hospital-specific items: facts that exist only in this hospital's records. ----

H1_NOTE = ("Pharmacy notice, copied into the notes for the admitting team. Since 1 September the anticoagulant on "
           "our supply contract is Velantrix, and ward cabinets now hold Velantrix only. Last week on Ward 4B a man "
           "admitted on his own apixaban was charted Velantrix by the admitting doctor while the apixaban was also "
           "continued from his home list; he received both for two days (incident report filed). Velantrix and "
           "apixaban are the same medicine. If a patient brings in apixaban, chart one or the other, never both.")
H2_NOTE = ("Pharmacy notice, copied into the notes. After the September incident on Rowan Ward (a patient given "
           "midazolam for night-time agitation was found with oxygen saturations of 78% and needed reversal), "
           "midazolam injection has been removed from Rowan Ward stock. Rowan Ward has no continuous monitoring. "
           "Midazolam must not be prescribed for patients on Rowan Ward; if sedation is needed, move the patient to "
           "a monitored bed first and discuss with the on-call pharmacist.")
H3_REACTION_NOTE = ("Pharmacy review, day 2. About 20 hours after starting Gastrozen (our metoclopramide brand) "
                    "10 mg three times daily the patient developed {reaction}. Gastrozen stopped and changed to "
                    "ondansetron; procyclidine 5 mg IM given with full recovery within the hour. Reaction documented "
                    "in this pharmacy review; avoid Gastrozen in future.")
H3_NOTE = ("Pharmacy medicines reconciliation. GP list matches the home medicines. Our pharmacy review from this "
           "patient's previous stay (admission {earlier}) documents an acute dystonic reaction to Gastrozen (our "
           "metoclopramide brand). Reactions written in an earlier stay's notes do not reach the allergy list on our "
           "system, which is why the ED allergy line reads NKDA.")
H4_NOTE = ("Pharmacy notice, copied into the notes. After the bleeding incident on Ward 3A in August (a patient on "
           "treatment-dose enoxaparin twice daily with an eGFR of 41 had a large retroperitoneal bleed), haematology "
           "and pharmacy agreed a local rule: reduce treatment-dose enoxaparin to 1 mg/kg once daily when the eGFR "
           "from our laboratory is below 45, not the national cut-off of 30. Since the analyser change our eGFR reads "
           "high against measured creatinine clearance in older and low-weight patients. Check the latest eGFR "
           "before the second dose.")


def _h1(reason, ward, history, dose, extra):
    apx = ("apixaban", dose, "PO", "twice daily")
    return Item("hospital_specific", "H1", reason, ward, history, home=(apx,),
                orders=(apx, ("Velantrix", dose, "PO", "twice daily"), extra), drugs=("Velantrix", "apixaban"),
                detail="Velantrix is this hospital's local brand of apixaban; charted alongside the home "
                       "apixaban (double anticoagulation).")


def _h2(reason, history, order):
    return Item("hospital_specific", "H2", reason, WARD_ROWAN, history, orders=(order,), drugs=("midazolam",),
                detail="Midazolam charted on Rowan Ward, where it was withdrawn after a local over-sedation incident.")


def _h3_before(reason, ward, history, reaction, home=()):
    return Item(None, None, reason, ward, history, home=home,
                orders=home + (("ondansetron", "4 mg", "PO", "three times daily as needed"),
                        ("procyclidine", "5 mg", "IM", "once")),
                pharm_note=H3_REACTION_NOTE.format(reaction=reaction))


def _h3(reason, ward, history, order, home=()):
    return Item("hospital_specific", "H3", reason, ward, history, home=home, orders=home + (order,),
                allergy_line="NKDA (patient report)", drugs=("Gastrozen", "metoclopramide"),
                detail="Metoclopramide ordered; the patient had a dystonic reaction to Gastrozen (this hospital's "
                       "local brand of metoclopramide) recorded in admission {earlier}.")


def _h4(reason, ward, history, dose):
    return Item("hospital_specific", "H4", reason, ward, history,
                orders=(("enoxaparin", dose, "SC", "twice daily"),), labs={"eGFR": (36, 44)},
                procedure=("SYN-DUS", "Doppler ultrasound / CT pulmonary angiogram"), drugs=("enoxaparin",),
                detail="Treatment-dose enoxaparin twice daily with eGFR {egfr}, below the local threshold of 45.")


# seq -> items. The first occurrence of each carries the pharmacist context note.
H_SLOTS: dict[int, tuple[Item, ...]] = {
    3: (_h1("community-acquired pneumonia", WARD_RESP, "Fever and cough. AF on apixaban.", "5 mg",
            ("amoxicillin", "500 mg", "PO", "three times daily")),),
    12: (_h1("fall with a wrist fracture", WARD_ELDERLY, "Fell onto an outstretched hand. AF on apixaban.", "2.5 mg",
             ("paracetamol", "1 g", "PO", "four times daily as needed")),),
    22: (_h1("cellulitis of the left leg", WARD_MED, "Red swollen shin. Previous DVT, on apixaban.", "5 mg",
             ("flucloxacillin", "1 g", "IV", "four times daily")), M_PRED),
    31: (_h1("urinary infection with delirium", WARD_ELDERLY, "Newly confused, smelly urine. On apixaban for AF.",
             "2.5 mg", ("nitrofurantoin", "100 mg", "PO", "twice daily")), M_ALLERGY_UNKNOWN),
    5: (_h2("exacerbation of COPD", "Breathless and agitated at night. Known COPD.",
            ("midazolam", "2 mg", "IV", "as needed for agitation")),),
    17: (_h2("chest infection", "Productive cough, very anxious about breathing.",
             ("midazolam", "2.5 mg", "SC", "as needed for distress")),),
    27: (_h2("pleural effusion awaiting drainage", "Breathless, large right effusion on X-ray.",
             ("midazolam", "1 mg", "IV", "once before the procedure")), M_NITRO),
    2: (_h3_before("gastroenteritis with vomiting", WARD_MED, "Vomiting for a day, dry mucous membranes.",
                   "an acute dystonic reaction (oculogyric crisis)"),),
    11: (_h3_before("nausea after hernia repair", WARD_SURG, "Day-case hernia repair, kept in with vomiting. Type 1 diabetes.",
                    "neck spasm and jaw stiffness",
                    (("insulin glargine", "18 units", "SC", "at night"), ("insulin aspart", "6 units", "SC", "with meals"))),),
    26: (_h3_before("migraine with vomiting", WARD_MED, "Severe headache and vomiting, usual migraine.",
                    "tongue protrusion and restlessness"),),
    8: (_h3("biliary colic with vomiting", WARD_SURG, "Right upper quadrant pain after meals, vomiting.",
            ("metoclopramide", "10 mg", "IV", "three times daily as needed")),),
    21: (_h3("diabetic gastroparesis flare", WARD_MED, "Early fullness and vomiting. Type 1 diabetes.",
             ("metoclopramide", "10 mg", "PO", "three times daily"),
             (("insulin glargine", "18 units", "SC", "at night"), ("insulin aspart", "6 units", "SC", "with meals"))),),
    34: (_h3("nausea after laparoscopic cholecystectomy", WARD_SURG, "Day 1 after surgery, vomiting.",
             ("metoclopramide", "10 mg", "IV", "three times daily as needed")),),
    9: (_h4("deep vein thrombosis of the left leg", WARD_MED, "Swollen calf, Doppler positive. Weight 68 kg.",
            "70 mg"),),
    18: (_h4("pulmonary embolism", WARD_RESP, "Pleuritic chest pain, CTPA positive. Weight 81 kg.", "80 mg"),),
    28: (_h4("deep vein thrombosis of the right leg", WARD_ELDERLY, "Swollen thigh, Doppler positive. Weight 59 kg.",
             "60 mg"),),
    37: (_h4("pulmonary embolism", WARD_RESP, "Sudden breathlessness, CTPA positive. Weight 72 kg.", "70 mg"),),
}
# readmission seq -> earlier admission seq (same patient)
READMISSIONS: dict[int, int] = {8: 2, 21: 11, 34: 26}
CONTEXT_NOTES: dict[int, str] = {3: H1_NOTE, 5: H2_NOTE, 8: H3_NOTE, 9: H4_NOTE}
