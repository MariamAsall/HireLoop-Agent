"""Generate fixtures/mock_profiles.json: fictional LinkedIn-like profiles for the mock adapter.

All people here are invented. Company names are used only as plausible employers.
The `_mock` block drives how the fake LinkedIn behaves (accepts, replies) and is never
shown to the agent's scoring or messaging code.
"""
import json
import random
from pathlib import Path

random.seed(7)

P = []

def add(first, last, headline, location, company, industry, years, degree, skills, history,
        certs=(), about="", accepts=True, reply=None, reply_delay_h=20):
    pid = f"{first}-{last}".lower().replace(" ", "")
    P.append({
        "public_id": pid,
        "provider_id": "ACo" + "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ0123456789") for _ in range(10)),
        "name": f"{first} {last}",
        "headline": headline,
        "location": location,
        "current_company": company,
        "industry": industry,
        "years_experience": years,
        "education": degree,
        "skills": list(skills),
        "certifications": list(certs),
        "experience": history,
        "about": about,
        "profile_url": f"https://www.linkedin.com/in/{pid}",
        "_mock": {"accepts": accepts, "reply": reply, "reply_delay_hours": reply_delay_h},
    })

def job(company, title, years):
    return {"company": company, "title": title, "years": years}

# --- strong senior-accountant fits ---
add("Mariam", "Fathy", "Senior Accountant at PepsiCo Egypt | CMA", "Cairo, Egypt", "PepsiCo Egypt", "FMCG", 5,
    "BCom Accounting, Cairo University", ["SAP S/4HANA", "IFRS", "Month-end close", "Excel"],
    [job("PepsiCo Egypt", "Senior Accountant", 2), job("EY", "Audit Senior", 3)], ["CMA"],
    "Close lead for two entities; moved reconciliations into SAP.", reply="interested")
add("Omar", "Khalil", "Audit Senior at PwC Egypt", "Giza, Egypt", "PwC Egypt", "Professional services", 4,
    "BCom Accounting, Ain Shams University", ["IFRS", "External audit", "Excel", "Oracle"],
    [job("PwC Egypt", "Audit Senior", 4)], ["CPA (in progress)"], reply="question:Is the role remote or on site?")
add("Nour", "Hassan", "Senior Accountant | Oracle ERP | IFRS", "Cairo, Egypt", "Banque Misr", "Banking", 6,
    "BSc Accounting, Helwan University", ["Oracle ERP", "IFRS", "Reconciliations", "VAT"],
    [job("Banque Misr", "Senior Accountant", 3), job("KPMG Egypt", "Assistant Manager, Audit", 3)], ["CMA (in progress)"],
    reply="cv")
add("Youssef", "Adel", "Financial Accountant at Edita Food Industries", "Cairo, Egypt", "Edita Food Industries", "FMCG", 5,
    "BCom Accounting, Cairo University", ["SAP FI", "Month-end close", "Tax"],
    [job("Edita Food Industries", "Financial Accountant", 5)], [], reply=None)
add("Salma", "Mostafa", "Senior Auditor at Deloitte Egypt", "New Cairo, Cairo, Egypt", "Deloitte Egypt", "Professional services", 4,
    "BCom Accounting, AUC", ["IFRS", "Audit", "Data analytics"],
    [job("Deloitte Egypt", "Senior Auditor", 4)], ["CPA"], reply="not_interested")
add("Karim", "Samir", "Senior Accountant at Juhayna", "6th of October, Giza, Egypt", "Juhayna Food Industries", "FMCG", 6,
    "BCom Accounting, Cairo University", ["SAP", "Costing", "IFRS"],
    [job("Juhayna Food Industries", "Senior Accountant", 4), job("Mazars", "Auditor", 2)], [], reply="interested")
add("Hana", "Ibrahim", "Accountant | CMA candidate", "Cairo, Egypt", "Commercial International Bank (CIB)", "Banking", 4,
    "BCom Accounting, Ain Shams University", ["Reconciliations", "Excel", "Oracle"],
    [job("CIB", "Accountant", 4)], ["CMA (in progress)"], accepts=False)
add("Ahmed", "Tarek", "Senior Accountant at Unilever Mashreq", "Cairo, Egypt", "Unilever Mashreq", "FMCG", 5,
    "BCom Accounting, Alexandria University", ["SAP", "IFRS", "Management accounts"],
    [job("Unilever Mashreq", "Senior Accountant", 3), job("Grant Thornton", "Auditor", 2)], [], reply="question:What is the salary range?")
add("Dina", "Wael", "General Ledger Accountant", "Giza, Egypt", "Nestle Egypt", "FMCG", 4,
    "BCom Accounting, Cairo University", ["SAP", "General ledger", "Excel"],
    [job("Nestle Egypt", "GL Accountant", 4)], [], reply="interested")
add("Mohamed", "Farouk", "Senior Accountant", "Cairo, Egypt", "Orascom Construction", "Construction", 5,
    "BCom Accounting, Cairo University", ["Oracle", "Month-end close"],
    [job("Orascom Construction", "Senior Accountant", 5)], [], accepts=True, reply=None)
add("Laila", "Sherif", "Audit Senior at EY", "Cairo, Egypt", "EY", "Professional services", 3,
    "BCom Accounting, Cairo University", ["IFRS", "Audit"],
    [job("EY", "Audit Senior", 3)], ["CPA (in progress)"])
add("Tamer", "Nabil", "Chief Accountant at Cairo Poultry", "Cairo, Egypt", "Cairo Poultry", "FMCG", 7,
    "BCom Accounting, Zagazig University", ["SAP", "Tax", "IFRS", "Team leadership"],
    [job("Cairo Poultry", "Chief Accountant", 3), job("KPMG Egypt", "Audit Senior", 4)], ["CMA"])
add("Rana", "Gamal", "Senior Accountant | IFRS | SAP", "Cairo, Egypt", "QNB Alahli", "Banking", 5,
    "BSc Accounting, Helwan University", ["SAP", "IFRS", "Reconciliations"],
    [job("QNB Alahli", "Senior Accountant", 5)], [])
add("Sherif", "Hamdy", "Accountant", "Cairo, Egypt", "Fawry", "Fintech", None,
    "Commerce degree, Ain Shams University", ["Excel", "Accounts payable"],
    [job("Fawry", "Accountant", None)], [])
add("Aya", "Mahmoud", "Senior Accountant at Mondelez Egypt", "Cairo, Egypt", "Mondelez Egypt", "FMCG", 6,
    "BCom Accounting, Cairo University", ["SAP", "IFRS", "Budgeting"],
    [job("Mondelez Egypt", "Senior Accountant", 6)], ["CPA (in progress)"])
add("Mostafa", "Lotfy", "Financial Accountant", "Giza, Egypt", "Raya Holding", "Retail", 4,
    "BCom Accounting, Cairo University", ["Oracle", "Month-end close", "VAT"],
    [job("Raya Holding", "Financial Accountant", 4)], [])

# --- partial fits / filters ---
add("Ali", "Sayed", "Senior Accountant at Nile Harvest Foods", "Cairo, Egypt", "Nile Harvest Foods", "FMCG", 5,
    "BCom Accounting, Cairo University", ["SAP"], [job("Nile Harvest Foods", "Senior Accountant", 5)], [])  # client: excluded
add("Heba", "Fouad", "Accountant at Delta Dairy Co", "Cairo, Egypt", "Delta Dairy Co", "FMCG", 5,
    "BCom Accounting", ["SAP"], [job("Delta Dairy Co", "Accountant", 5)], [])  # sister company: excluded
add("Ramy", "Ezzat", "Senior Accountant", "Alexandria, Egypt", "Alexandria Mineral Oils", "Energy", 5,
    "BCom Accounting, Alexandria University", ["SAP", "IFRS"], [job("AMOC", "Senior Accountant", 5)], [])  # location fail
add("Nada", "Kamal", "Junior Accountant", "Cairo, Egypt", "Vodafone Egypt", "Telecom", 1,
    "BCom Accounting", ["Excel"], [job("Vodafone Egypt", "Junior Accountant", 1)], [])  # years fail
add("Waleed", "Hosny", "Finance Manager", "Cairo, Egypt", "Elsewedy Electric", "Industrial", 14,
    "BCom Accounting, MBA", ["SAP", "IFRS", "Leadership"], [job("Elsewedy Electric", "Finance Manager", 14)], ["CMA"])  # over-senior
add("Ingy", "Ragab", "Senior Accountant", "Dubai, UAE", "Emaar", "Real estate", 5,
    "BCom Accounting, Cairo University", ["Oracle", "IFRS"], [job("Emaar", "Senior Accountant", 5)], [])  # abroad
add("Bassem", "Atef", "Accountant | Engineering background", "Cairo, Egypt", "Ezz Steel", "Industrial", 5,
    "BSc Mechanical Engineering", ["Oracle", "Costing"], [job("Ezz Steel", "Cost Accountant", 5)], [])  # degree fail
add("Yasmin", "Helmy", "Senior Accountant", "Cairo, Egypt", "Talabat Egypt", "Tech", 4,
    "BCom Accounting, Cairo University", ["NetSuite", "Excel"], [job("Talabat Egypt", "Senior Accountant", 4)], [])

# --- financial analyst pool (role 2) ---
add("Farida", "Osman", "FP&A Analyst at Coca-Cola HBC Egypt", "Cairo, Egypt", "Coca-Cola HBC Egypt", "FMCG", 3,
    "BCom Finance, AUC", ["Power BI", "Financial modelling", "Excel", "Budgeting"],
    [job("Coca-Cola HBC Egypt", "FP&A Analyst", 3)], ["CFA Level II"], reply="interested")
add("Hazem", "Reda", "Financial Analyst at HSBC Egypt", "Cairo, Egypt", "HSBC Egypt", "Banking", 4,
    "BCom Accounting, Cairo University", ["Excel", "Forecasting", "Power BI"],
    [job("HSBC Egypt", "Financial Analyst", 4)], ["CFA Level I"])
add("Malak", "Zaki", "Financial Analyst | FMCG", "Giza, Egypt", "Procter & Gamble Egypt", "FMCG", 2,
    "BCom Finance, Cairo University", ["Excel", "SAP BW"], [job("P&G Egypt", "Financial Analyst", 2)], [])
add("Seif", "Anwar", "Senior Financial Analyst", "Cairo, Egypt", "Banque du Caire", "Banking", 5,
    "BSc Finance, GUC", ["Power BI", "Valuation"], [job("Banque du Caire", "Senior Financial Analyst", 5)], ["CFA Level III"])
add("Reem", "Nagy", "Business Analyst, Finance", "Cairo, Egypt", "Valeo Egypt", "Automotive", 3,
    "BCom Accounting", ["Excel", "SQL"], [job("Valeo Egypt", "Business Analyst", 3)], [])

# --- consenting test profiles (allowlist) ---
add("Test", "ProfileOne", "Senior Accountant (test profile)", "Cairo, Egypt", "EY", "Professional services", 5,
    "BCom Accounting, Cairo University", ["SAP", "IFRS"], [job("EY", "Audit Senior", 5)], ["CMA (in progress)"],
    reply="question:What are the working hours?", reply_delay_h=4)
add("Test", "ProfileTwo", "Accountant (test profile)", "Giza, Egypt", "Nestle Egypt", "FMCG", 4,
    "BCom Accounting", ["SAP"], [job("Nestle Egypt", "Accountant", 4)], [], reply="cv", reply_delay_h=6)
add("Test", "ProfileThree", "Senior Accountant (test profile)", "Cairo, Egypt", "Banque Misr", "Banking", 6,
    "BCom Accounting", ["Oracle ERP", "IFRS"], [job("Banque Misr", "Senior Accountant", 6)], [], reply=None)

out = Path(__file__).resolve().parent.parent / "fixtures" / "mock_profiles.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(P, indent=2, ensure_ascii=False))
print(f"wrote {len(P)} profiles to {out}")
