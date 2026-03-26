import streamlit as st
import requests
import pandas as pd
import json
import io

BASE_URL = "http://localhost:8000"

# -----------------------------
# CONFIG + THEME
# -----------------------------
st.set_page_config(page_title="Expense AI", layout="wide")

st.markdown("""
<style>
.stApp { background-color: #f5f7fb; }

section[data-testid="stSidebar"] {
    background-color: #111827;
}
section[data-testid="stSidebar"] * {
    color: white !important;
}

.card {
    background: white;
    padding: 20px;
    border-radius: 16px;
    box-shadow: 0 4px 20px rgba(0,0,0,0.04);
    margin-bottom: 20px;
}

.stButton>button {
    border-radius: 10px;
    height: 42px;
    font-weight: 600;
    background-color: #4f46e5;
    color: white;
}

</style>
""", unsafe_allow_html=True)

# -----------------------------
# SESSION
# -----------------------------
if "token" not in st.session_state:
    st.session_state.token = None
    st.session_state.role = None
    st.session_state.extracted = None
    st.session_state.file = None

# -----------------------------
# HELPERS
# -----------------------------
def headers():
    return {"Authorization": f"Bearer {st.session_state.token}"}

# -----------------------------
# AUTH PAGE
# -----------------------------
def auth_page():
    st.title("💳 Expense AI")

    tab1, tab2 = st.tabs(["Login", "Register"])

    with tab1:
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")

        if st.button("Login"):
            res = requests.post(f"{BASE_URL}/login", json={
                "email": email,
                "password": password
            })

            if res.status_code == 200:
                token = res.json()["access_token"]
                profile = requests.get(
                    f"{BASE_URL}/profile",
                    headers={"Authorization": f"Bearer {token}"}
                ).json()

                st.session_state.token = token
                st.session_state.role = profile["role"]
                st.rerun()
            else:
                st.error(res.text)

    with tab2:
        name = st.text_input("Name")
        email = st.text_input("Email ")
        password = st.text_input("Password ", type="password")
        role = st.selectbox("Role", ["user", "admin"])

        if st.button("Register"):
            res = requests.post(f"{BASE_URL}/register", json={
                "name": name,
                "email": email,
                "password": password,
                "role": role
            })

            if res.status_code == 200:
                st.success("Registered")
            else:
                st.error(res.text)

# -----------------------------
# USER DASHBOARD
# -----------------------------
def user_dashboard():

    st.sidebar.markdown("## 💳 Expense AI")
    menu = st.sidebar.radio("", ["📤 Upload", "📊 Dashboard", "📥 Export", "🚪 Logout"])

    # -----------------------------
    # UPLOAD
    # -----------------------------
    if menu == "📤 Upload":
        st.title("📤 Upload Invoice")

        st.markdown('<div class="card">', unsafe_allow_html=True)

        file = st.file_uploader("Upload PDF or PNG", type=["pdf", "png"])

        if file:
            st.session_state.file = file
            st.success(file.name)

        if st.button("🚀 Extract") and st.session_state.file:
            with st.spinner("Extracting..."):
                res = requests.post(
                    f"{BASE_URL}/extract",
                    files={"file": st.session_state.file},
                    headers=headers()
                )

            if res.status_code == 200:
                st.session_state.extracted = res.json()["data"]
                st.success("Done")
            else:
                st.error(res.text)

        st.markdown('</div>', unsafe_allow_html=True)

        # -----------------------------
        # REVIEW
        # -----------------------------
        if st.session_state.extracted:
            st.title("📝 Review")

            fields = requests.get(
                f"{BASE_URL}/fields",
                headers=headers()
            ).json()

            edited = []

            for i, row in enumerate(st.session_state.extracted):
                st.markdown('<div class="card">', unsafe_allow_html=True)

                cols = st.columns(3)
                new_row = {}

                for idx, f in enumerate(fields):
                    key = f["field_key"]

                    with cols[idx % 3]:
                        val = st.text_input(
                            f["label"],
                            value=row.get(key, ""),
                            key=f"{i}_{key}"
                        )
                    new_row[key] = val

                edited.append(new_row)

                st.markdown('</div>', unsafe_allow_html=True)

            categories = requests.get(
                f"{BASE_URL}/categories",
                headers=headers()
            ).json()

            cat_map = {c["name"]: c["id"] for c in categories}

            col1, col2 = st.columns([3,1])

            with col1:
                selected = st.selectbox("Category", list(cat_map.keys()))

            with col2:
                if st.button("💾 Save"):
                    payload = {"data": edited}

                    res = requests.post(
                        f"{BASE_URL}/save-expense",
                        headers=headers(),
                        files={
                            "file": st.session_state.file,
                            "data": (None, json.dumps(payload)),
                            "category_id": (None, str(cat_map[selected]))
                        }
                    )

                    if res.status_code == 200:
                        st.success("Saved")
                        st.session_state.extracted = None
                        st.session_state.file = None
                    else:
                        st.error(res.text)

    # -----------------------------
    # DASHBOARD
    # -----------------------------
    elif menu == "📊 Dashboard":
        st.title("📊 Dashboard")

        res = requests.get(f"{BASE_URL}/expenses", headers=headers())
        data = res.json()["data"]

        if not data:
            st.info("No data")
            return

        df = pd.DataFrame(data)

        col1, col2, col3 = st.columns(3)

        col1.metric("Total", len(df))
        col2.metric("Amount", f"₹ {df['amount'].sum():,.0f}")
        col3.metric("Categories", df["category"].nunique())

        st.dataframe(df, use_container_width=True)

    # -----------------------------
    # EXPORT
    # -----------------------------
    elif menu == "📥 Export":
        st.title("📥 Export")

        res = requests.get(f"{BASE_URL}/expenses", headers=headers())
        df = pd.DataFrame(res.json()["data"])

        if df.empty:
            st.info("No data")
            return

        col1, col2 = st.columns(2)

        with col1:
            st.download_button(
                "CSV",
                df.to_csv(index=False),
                "expenses.csv"
            )

        with col2:
            output = io.BytesIO()
            df.to_excel(output, index=False)

            st.download_button(
                "Excel",
                output.getvalue(),
                "expenses.xlsx"
            )

    elif menu == "🚪 Logout":
        st.session_state.token = None
        st.rerun()

# -----------------------------
# ADMIN
# -----------------------------
def admin_dashboard():

    st.sidebar.markdown("## Admin Panel")
    menu = st.sidebar.radio("", ["Categories", "Fields", "Expenses", "Logout"])

    if menu == "Categories":
        st.title("📂 Categories")

        name = st.text_input("Name")

        if st.button("Add"):
            requests.post(
                f"{BASE_URL}/categories",
                json={"name": name},
                headers=headers()
            )

        res = requests.get(f"{BASE_URL}/categories", headers=headers())
        st.dataframe(pd.DataFrame(res.json()))

    elif menu == "Fields":
        st.title("🧠 Fields")

        label = st.text_input("Label")
        key = st.text_input("Key")
        dtype = st.selectbox("Type", ["text", "number", "date", "dropdown"])

        if st.button("Add Field"):
            requests.post(
                f"{BASE_URL}/fields",
                json={
                    "label": label,
                    "field_key": key,
                    "data_type": dtype
                },
                headers=headers()
            )

        res = requests.get(f"{BASE_URL}/fields", headers=headers())
        st.dataframe(pd.DataFrame(res.json()))

    elif menu == "Expenses":
        st.title("📊 All Expenses")

        res = requests.get(f"{BASE_URL}/expenses", headers=headers())
        df = pd.DataFrame(res.json()["data"])

        st.dataframe(df, use_container_width=True)

    elif menu == "Logout":
        st.session_state.token = None
        st.rerun()

# -----------------------------
# MAIN
# -----------------------------
if not st.session_state.token:
    auth_page()
else:
    if st.session_state.role == "admin":
        admin_dashboard()
    else:
        user_dashboard()