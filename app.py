from flask import Flask, render_template, request, redirect, url_for, flash
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from flask_bcrypt import Bcrypt
import sqlite3
import numpy as np
import pickle
import os
import re
import logging

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "change-me-before-production")

bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "warning"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE_DIR, "database.db")
MODEL_PATH = os.path.join(BASE_DIR, "credit_model.pkl")

logging.basicConfig(level=logging.INFO)

# ---------------- HELPERS ----------------
def get_db_connection():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def safe_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_phone(value):
    return re.sub(r"\D", "", value or "")


def is_valid_email(value):
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value or ""))


# ---------------- USER ----------------
class User(UserMixin):
    def __init__(self, id, name, email, phone, role):
        self.id = id
        self.name = name
        self.email = email
        self.phone = phone
        self.role = role

    @property
    def is_admin(self):
        return self.role == "admin"


@login_manager.user_loader
def load_user(user_id):
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id,name,email,phone,role FROM users WHERE id=?", (user_id,))
        row = cur.fetchone()
    return User(*row) if row else None


# ---------------- DATABASE ----------------
def init_db():
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'customer'
        )
        """)


init_db()


# ---------------- MODEL ----------------
model = None
if os.path.exists(MODEL_PATH):
    try:
        with open(MODEL_PATH, "rb") as f:
            model = pickle.load(f)
    except Exception as ex:
        logging.exception("Failed to load credit model")


# ---------------- CREDIT LIMIT ----------------
def calculate_limit(income, score, loans):
    base = income * 0.3

    if score >= 750:
        base *= 1.5
    elif score >= 650:
        base *= 1.3
    elif score >= 550:
        base *= 1.1
    else:
        base *= 0.6

    base -= loans * 5000
    return max(20000, int(base))


# ---------------- EMI ----------------
def calculate_emi(principal, rate, tenure):
    monthly_rate = rate / (12 * 100)

    if tenure <= 0:
        return None

    if monthly_rate == 0:
        return int(principal / tenure)

    emi = principal * monthly_rate * ((1 + monthly_rate) ** tenure) / ((1 + monthly_rate) ** tenure - 1)
    return int(round(emi))


# ---------------- APPROVAL ----------------
def approval_percentage(score, income, loans, years):
    if score >= 750:
        percent = 85
    elif score >= 700:
        percent = 75
    elif score >= 650:
        percent = 65
    elif score >= 600:
        percent = 55
    elif score >= 550:
        percent = 45
    else:
        percent = 30

    if income >= 80000:
        percent += 10
    elif income >= 50000:
        percent += 5
    elif income < 25000:
        percent -= 10

    if years >= 5:
        percent += 5
    elif years < 2:
        percent -= 10

    percent -= loans * 7
    return max(5, min(95, percent))


# ---------------- AI ----------------
def ai_explanation(score, income, loans, years):
    reasons = []
    suggestions = []

    if score < 600:
        reasons.append("Low credit score affects approval")
        suggestions.append("Improve credit score above 650")
    elif score >= 750:
        reasons.append("Strong credit score improves approval")
    else:
        reasons.append("Average credit score")
        suggestions.append("Increase score above 750")

    if income < 30000:
        reasons.append("Income level is low")
        suggestions.append("Increase income or reduce loan amount")
    else:
        reasons.append("Income level is stable")

    if loans > 2:
        reasons.append("Multiple loans increase risk")
        suggestions.append("Reduce existing loans")

    if years < 2:
        reasons.append("Short employment history")
        suggestions.append("Maintain job stability")
    else:
        reasons.append("Stable employment history")

    return reasons, suggestions


# ---------------- ROUTES ----------------
@app.route("/")
def home():
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = normalize_phone(request.form.get("phone", ""))
        password = request.form.get("password", "")

        if not name or not email or not phone or not password:
            flash("All fields are required.", "danger")
            return render_template("register.html")

        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return render_template("register.html")

        if not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("register.html")

        if len(phone) < 7:
            flash("Please enter a valid phone number.", "danger")
            return render_template("register.html")

        hashed_password = bcrypt.generate_password_hash(password).decode("utf-8")

        try:
            with get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO users (name, email, phone, password) VALUES (?, ?, ?, ?)",
                    (name, email, phone, hashed_password)
                )
            flash("Account created successfully.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("Email or phone is already registered.", "danger")
        except Exception:
            logging.exception("Database error during registration")
            flash("Unable to create account. Please try again.", "danger")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        login_input = request.form.get("login", "").strip()
        password = request.form.get("password", "")

        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, name, email, phone, password, role FROM users WHERE email=? OR phone=?",
                (login_input, login_input),
            )
            user = cur.fetchone()

        if user and bcrypt.check_password_hash(user[4], password):
            login_user(User(user[0], user[1], user[2], user[3], user[5]))
            return redirect(url_for("dashboard"))

        flash("Invalid login credentials.", "danger")

    return render_template("login.html")


@app.route("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/result", methods=["POST"])
@login_required
def result():
    age = safe_int(request.form.get("age"))
    income = safe_float(request.form.get("income"))
    loan = safe_float(request.form.get("loan_amount"))
    score = safe_int(request.form.get("credit_score"))
    years = safe_int(request.form.get("years_employed"))
    loans = safe_int(request.form.get("existing_loans"))

    if None in [age, income, loan, score, years, loans]:
        flash("Please fill in all required numeric fields.", "danger")
        return redirect(url_for("dashboard"))

    features = np.array([[age, income, loan, score, years, loans]])
    try:
        result_model = int(model.predict(features)[0]) if model else 0
    except Exception:
        logging.exception("Model prediction failed")
        result_model = 0

    prediction = "High Risk" if result_model == 1 else "Low Risk"

    confidence = 0.0
    if model is not None and hasattr(model, "predict_proba"):
        try:
            proba = model.predict_proba(features)[0]
            confidence = round(float(proba[result_model]) * 100, 1)
        except Exception:
            logging.exception("Model probability failed")
            confidence = 0.0

    credit_limit = calculate_limit(income, score, loans)
    approval = approval_percentage(score, income, loans, years)
    reasons, suggestions = ai_explanation(score, income, loans, years)

    if approval >= 80:
        approval_category = "Excellent"
    elif approval >= 65:
        approval_category = "Strong"
    elif approval >= 50:
        approval_category = "Moderate"
    else:
        approval_category = "Needs Improvement"

    loan_decision = "Approved" if approval >= 60 and prediction == "Low Risk" else "Declined"
    decision_color = "approved" if loan_decision == "Approved" else "rejected"
    risk_note = (
        "The applicant shows a strong repayment profile and is ready for lending." if prediction == "Low Risk"
        else "The applicant requires further review due to a higher risk profile."
    )

    emi_value = None
    emi_amount = request.form.get("emi_amount")
    interest_rate = request.form.get("interest_rate")
    tenure = safe_int(request.form.get("tenure"))
    principal = safe_float(emi_amount)
    rate = None

    if interest_rate:
        rate_text = interest_rate.replace("%", "").strip()
        rate = safe_float(rate_text)

    if principal is not None and rate is not None and tenure is not None:
        emi_value = calculate_emi(principal, rate, tenure)

    return render_template(
        "result.html",
        prediction=prediction,
        score_value=score,
        credit_limit=credit_limit,
        approval=approval,
        approval_category=approval_category,
        loan_decision=loan_decision,
        decision_color=decision_color,
        confidence=confidence,
        risk_note=risk_note,
        reasons=reasons,
        suggestions=suggestions,
        emi_value=emi_value,
        loan=loan,
        income=income,
        existing_loans=loans,
        years_employed=years,
        tenure=tenure,
        interest_rate=interest_rate,
    )


if __name__ == "__main__":
    app.run(debug=True)

    