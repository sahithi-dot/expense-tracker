from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, Header
from sqlalchemy.orm import Session
import models
from database import engine, Base, SessionLocal
from auth import hash_password, verify_password, create_access_token, SECRET_KEY
from fastapi.security import OAuth2PasswordBearer
from jose import jwt, JWTError
from pydantic import BaseModel
import shutil
import os
from typing import Optional
import boto3
import uuid
from dotenv import load_dotenv
from datetime import datetime
import base64
import json
import re
from pdf2image import convert_from_bytes
from io import BytesIO
import fitz
from fastapi.responses import StreamingResponse
import pandas as pd
from io import StringIO
import csv


load_dotenv()

Base.metadata.create_all(bind=engine)

app = FastAPI()
# oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")
def get_token(authorization: str = Header(None)):
    print("AUTH HEADER:", authorization)  # 👈 ADD THIS

    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header")

    return authorization.replace("Bearer ", "")

ALGORITHM = "HS256"

UPLOAD_DIR = "uploads"

if not os.path.exists(UPLOAD_DIR):
    os.makedirs(UPLOAD_DIR)

AWS_ACCESS_KEY = os.getenv("AWS_ACCESS_KEY_ID")
AWS_SECRET_KEY = os.getenv("AWS_SECRET_ACCESS_KEY")
AWS_REGION = os.getenv("region_name")
BUCKET_NAME = os.getenv("BUCKET_NAME")


s3 = boto3.client(
    "s3",
    aws_access_key_id=AWS_ACCESS_KEY,
    aws_secret_access_key=AWS_SECRET_KEY,
    region_name=AWS_REGION
)

bedrock = boto3.client(
    "bedrock-runtime",
    region_name="us-east-1",  # IMPORTANT
    aws_access_key_id=AWS_ACCESS_KEY,
    aws_secret_access_key=AWS_SECRET_KEY
)

# -----------------------------
# DB
# -----------------------------
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# -----------------------------
# REQUEST SCHEMAS
# -----------------------------
class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    role: str = "user"

class LoginRequest(BaseModel):
    email: str
    password: str

class CategoryCreate(BaseModel):
    name: str
    
class ExpenseCreate(BaseModel):
    category_id: int
    amount: float
    description: str
    
class ExpenseCreate(BaseModel):
    category_id: int
    amount: float
    description: str
    file_url: Optional[str] = None
    extracted_data: Optional[dict] = None
    
class FieldCreate(BaseModel):
    label: str
    field_key: str
    data_type: str  # text, number, date, dropdown
    is_required: bool = False
    dropdown_options: Optional[list[str]] = None
    
class SystemConfigRequest(BaseModel):
    s3_bucket: str
    aws_region: str
    bedrock_model: str
    bedrock_region: str
    max_file_size: int = 20
    
# -----------------------------
# REGISTER
# -----------------------------
@app.post("/register")
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    existing = db.query(models.User).filter(
        models.User.email == data.email
    ).first()

    if existing:
        raise HTTPException(status_code=400, detail="Email already exists")

    if data.role not in ["user", "admin"]:
        raise HTTPException(status_code=400, detail="Invalid role")

    user = models.User(
        name=data.name,
        email=data.email,
        password=hash_password(data.password),
        role=data.role
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    return {"message": "User registered successfully"}

# -----------------------------
# LOGIN
# -----------------------------
@app.post("/login")
def login(data: LoginRequest, db: Session = Depends(get_db)):

    user = db.query(models.User).filter(
        models.User.email == data.email
    ).first()

    if not user or not verify_password(data.password, user.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    token = create_access_token({
        "sub": user.email,
        "user_id": user.id,
        "role": user.role
    })

    return {
        "access_token": token,
        "token_type": "bearer"
    }

def get_current_user(
    token: str = Depends(get_token),
    db: Session = Depends(get_db)
):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])

        email = payload.get("sub")

        if not email:
            raise HTTPException(status_code=401, detail="Invalid token")

        user = db.query(models.User).filter(
            models.User.email == email
        ).first()

        if not user:
            raise HTTPException(status_code=401, detail="User not found")

        return user

    except Exception as e:
        print("AUTH ERROR:", str(e))
        raise HTTPException(status_code=401, detail="Invalid token")

# -----------------------------
# PROFILE
# -----------------------------
@app.get("/profile")
def profile(user: models.User = Depends(get_current_user)):
    return {
        "id": user.id,
        "email": user.email,
        "role": user.role
    }

# -----------------------------
# RBAC - ADMIN ONLY
# -----------------------------
def require_admin(user: models.User = Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admins only")
    return user

# -----------------------------
# CREATE CATEGORY (ADMIN)
# -----------------------------
@app.post("/categories")
def create_category(
    data: CategoryCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_admin)
):
    existing = db.query(models.ExpenseCategory).filter(
        models.ExpenseCategory.name == data.name
    ).first()

    if existing:
        raise HTTPException(status_code=400, detail="Category already exists")

    category = models.ExpenseCategory(name=data.name)

    db.add(category)
    db.commit()
    db.refresh(category)

    return {"message": "Category created", "id": category.id}

# -----------------------------
# GET CATEGORIES (ALL USERS)
# -----------------------------
@app.get("/categories")
def get_categories(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    categories = db.query(models.ExpenseCategory).all()

    return [
        {"id": c.id, "name": c.name}
        for c in categories
    ]
    
    

#expenses
@app.post("/expenses")
def create_expense(
    data: ExpenseCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    # validate category
    category = db.query(models.ExpenseCategory).filter(
        models.ExpenseCategory.id == data.category_id
    ).first()

    if not category:
        raise HTTPException(status_code=400, detail="Invalid category")

    expense = models.Expense(
    user_id=user.id,
    category_id=data.category_id,
    amount=data.amount,
    description=data.description,
    file_url=data.file_url,   # NEW
    upload_status="SUCCESS" if data.file_url else "FAILED",
    extracted_data=json.dumps(data.extracted_data) if data.extracted_data else None  # 🔥 ADD THIS
)

    db.add(expense)
    db.commit()
    db.refresh(expense)

    return {"message": "Expense created", "id": expense.id}


# @app.get("/expenses")
# def get_expenses(
#     user_id: int = None,
#     db: Session = Depends(get_db),
#     user: models.User = Depends(get_current_user)
# ):
#     # USER → only their own data
#     if user.role == "user":
#         expenses = db.query(models.Expense).filter(
#             models.Expense.user_id == user.id
#         ).all()

#     # ADMIN
#     else:
#         if user_id:
#             expenses = db.query(models.Expense).filter(
#                 models.Expense.user_id == user_id
#             ).all()
#         else:
#             expenses = db.query(models.Expense).all()

#     return [
#         {
#             "id": e.id,
#             "amount": e.amount,
#             "description": e.description,
#             "category": e.category.name,
#             "user_id": e.user_id,
#             "file_url": e.file_url,
#             "upload_status": e.upload_status
#         }
#         for e in expenses
#     ]

@app.get("/expenses")
def get_expenses(
    page: int = 1,
    limit: int = 10,
    category_id: int = None,
    status: str = None,
    search: str = None,
    user_id: int = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    try:
        query = db.query(models.Expense)

        # -----------------------------
        # ROLE-BASED FILTER
        # -----------------------------
        if user.role == "user":
            query = query.filter(models.Expense.user_id == user.id)
        else:
            if user_id:
                query = query.filter(models.Expense.user_id == user_id)

        # -----------------------------
        # CATEGORY FILTER
        # -----------------------------
        if category_id:
            query = query.filter(models.Expense.category_id == category_id)

        # -----------------------------
        # STATUS FILTER
        # -----------------------------
        if status:
            query = query.filter(models.Expense.status == status)

        # -----------------------------
        # SEARCH (description + extracted_data)
        # -----------------------------
        if search:
            query = query.filter(
                models.Expense.description.ilike(f"%{search}%") |
                models.Expense.extracted_data.ilike(f"%{search}%")
            )

        # -----------------------------
        # TOTAL COUNT
        # -----------------------------
        total = query.count()

        # -----------------------------
        # PAGINATION
        # -----------------------------
        offset = (page - 1) * limit

        expenses = query.order_by(
            models.Expense.created_at.desc()
        ).offset(offset).limit(limit).all()

        # -----------------------------
        # RESPONSE FORMAT
        # -----------------------------
        data = []
        for e in expenses:
            data.append({
                "id": e.id,
                "amount": e.amount,
                "description": e.description,
                "category": e.category.name if e.category else None,
                "user_id": e.user_id,
                "file_url": e.file_url,
                "status": getattr(e, "status", None),
                "upload_status": e.upload_status,
                "created_at": e.created_at,
                "extracted_data": json.loads(e.extracted_data) if e.extracted_data else None
            })

        return {
            "total": total,
            "page": page,
            "limit": limit,
            "data": data
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
@app.get("/users")
def get_users(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admins only")

    users = db.query(models.User).all()

    return [
        {"id": u.id, "email": u.email}
        for u in users
    ]
    
    
@app.post("/upload")
async def upload_file(
    file: UploadFile = File(...),
    category: str = Form(...),
    user: models.User = Depends(get_current_user)
):
    try:
        print("\n--- UPLOAD DEBUG START ---")

        # -----------------------------
        # INPUT DEBUG
        # -----------------------------
        print("User:", user)
        print("User email:", getattr(user, "email", None))
        print("Category:", category)
        print("File object:", file)
        print("Filename:", file.filename)

        # -----------------------------
        # VALIDATION
        # -----------------------------
        if not file:
            print("ERROR: file is None")
            raise HTTPException(status_code=400, detail="File is required")

        if not category:
            print("ERROR: category is None")
            raise HTTPException(status_code=400, detail="Category is required")

        # -----------------------------
        # SAFE FILENAME
        # -----------------------------
        filename = file.filename or "uploaded_file"
        print("Final filename:", filename)

        # -----------------------------
        # PATH BUILDING
        # -----------------------------
        file_id = str(uuid.uuid4())
        now = datetime.utcnow()
        year = now.strftime("%Y")
        month = now.strftime("%B")

        employee_code = user.email
        print("Employee code:", employee_code)

        file_key = f"{year}/{month}/{employee_code}/{category}/{file_id}_{filename}"
        print("S3 Key:", file_key)

        # -----------------------------
        # READ FILE CONTENT
        # -----------------------------
        file_content = await file.read()
        print("File content type:", type(file_content))
        print("File content length:", len(file_content) if file_content else "None")

        if not file_content:
            print("ERROR: file_content is empty or None")
            raise HTTPException(status_code=400, detail="Empty file")

        # -----------------------------
        # S3 UPLOAD
        # -----------------------------
        # print("Uploading to S3...")
        # print("BUCKET_NAME:", BUCKET_NAME)
        # print("AWS_REGION:", AWS_REGION)
        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=file_key,
            Body=file_content
        )
        print("Upload success")

        file_url = f"https://{BUCKET_NAME}.s3.{AWS_REGION}.amazonaws.com/{file_key}"
        print("File URL:", file_url)

        print("--- UPLOAD DEBUG END ---\n")

        return {"file_url": file_url}

    except Exception as e:
        print("UPLOAD ERROR:", str(e))
        print("--- UPLOAD DEBUG FAILED ---\n")
        raise HTTPException(status_code=500, detail=str(e))
    
    
@app.post("/retry-upload/{expense_id}")
async def retry_upload(
    expense_id: int,
    file: UploadFile = File(...),
    category: str = Form(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    expense = db.query(models.Expense).filter(
        models.Expense.id == expense_id
    ).first()

    if not expense:
        raise HTTPException(status_code=404, detail="Expense not found")

    try:
        file_id = str(uuid.uuid4())
        now = datetime.utcnow()
        year = now.strftime("%Y")
        month = now.strftime("%B")

        employee_code = user.email
        filename = file.filename or "file"

        file_key = f"{year}/{month}/{employee_code}/{category}/{file_id}_{filename}"

        file_content = await file.read()

        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=file_key,
            Body=file_content
        )

        file_url = f"https://{BUCKET_NAME}.s3.{AWS_REGION}.amazonaws.com/{file_key}"

        # ✅ UPDATE EXISTING EXPENSE
        expense.file_url = file_url
        expense.upload_status = "SUCCESS"

        db.commit()

        return {"message": "Retry successful", "file_url": file_url}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    
FIELDS = [
    "SN",
    "Expense name",
    "Value (INR)",
    "Type",
    "Invoice number",
    "Date",
    "Purpose",
    "Reimbursed Y/N"
]

def build_prompt(base64_file):
    fields_text = "\n".join([f"- {f}" for f in FIELDS])

    return f"""
You are an AI invoice parser.

Extract ONLY these fields:
{fields_text}

Return STRICT JSON only.

Format:
{{
  "SN": "",
  "Expense name": "",
  "Value (INR)": "",
  "Type": "",
  "Invoice number": "",
  "Date": "",
  "Purpose": "",
  "Reimbursed Y/N": ""
}}

Rules:
- No explanation
- No extra text
- If missing → return ""

Invoice (base64):
{base64_file}
"""


# -----------------------------
# JSON PARSER (ROBUST)
# ----------------------------

def extract_json(text):
    try:
        text = text.strip()

        # HANDLE ARRAY RESPONSE
        if text.startswith("["):
            parsed = json.loads(text)
            print("PARSED ARRAY:", parsed)

            # remove empty rows
            cleaned = [row for row in parsed if any(row.values())]

            return cleaned   # ✅ RETURN FULL LIST

        # HANDLE SINGLE OBJECT
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            raise Exception("No JSON found")

        return [json.loads(match.group())]  # wrap in list

    except Exception:
        print("❌ FAILED TO PARSE JSON")
        print("RAW AI RESPONSE:", text)
        raise Exception("Invalid JSON from AI")


# -----------------------------
# BEDROCK EXTRACTION
# -----------------------------
def extract_with_bedrock(file_bytes, filename, db):
    try:
        print("\nSTEP 1: Preparing request...")

        filename = filename.lower()

        # -----------------------------
        # FILE TYPE DETECTION
        # -----------------------------
        if filename.endswith(".png"):
            media_type = "image/png"
        elif filename.endswith(".jpg") or filename.endswith(".jpeg"):
            media_type = "image/jpeg"
        elif filename.endswith(".pdf"):
            media_type = "application/pdf"
        else:
            raise Exception("Unsupported file type")
        
        # -----------------------------
        # FETCH FIELDS FROM DB
        # -----------------------------
        fields = db.query(models.FieldDefinition).filter(
            models.FieldDefinition.is_active == True
        ).order_by(models.FieldDefinition.display_order).all()

        if not fields:
            raise Exception("No active fields configured")

         # -----------------------------
        # BUILD DYNAMIC PROMPT
        # -----------------------------
        field_text = ""

        for f in fields:
            field_text += f"""
- {f.label}
  key: {f.field_key}
  type: {f.data_type}
  required: {f.is_required}
"""
            if f.data_type == "dropdown" and f.dropdown_options:
                field_text += f"  options: {f.dropdown_options}\n"

        prompt = f"""
You are an invoice table extraction system.

Extract ALL rows from the invoice table.

Fields:
{field_text}

Instructions:
- Each row must be a separate JSON object
- Return a JSON ARRAY
- Extract ALL rows
- If value missing → ""

Example:
[
  {{
    "sn": "1",
    "expense_name": "...",
    "value_inr": "...",
    ...
  }}
]

Rules:
- No explanation
- No markdown
- Only JSON array
"""

        print("STEP 2: Calling Bedrock...")


        # -----------------------------
        # REQUEST BODY
        # -----------------------------
        body = {
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": 1000,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": base64.b64encode(file_bytes).decode("utf-8")
                            }
                        },
                        {
                            "type": "text",
                            "text": prompt
                        }
                    ]
                }
            ]
        }

        print("STEP 2: Calling Bedrock...")

        response = bedrock.invoke_model(
            modelId="us.anthropic.claude-sonnet-4-20250514-v1:0",
            body=json.dumps(body).encode("utf-8")   # ✅ FIXED
        )

        print("STEP 3: Got response")

        raw = response["body"].read().decode()
        print("RAW RESPONSE:\n", raw)

        result = json.loads(raw)

        text = result["content"][0]["text"]
        print("MODEL TEXT:\n", text)

        return extract_json(text)

    except Exception as e:
        print("❌ BEDROCK ERROR:", str(e))
        raise

# def validate_file(file: UploadFile, content: bytes):
#     allowed_types = ["application/pdf", "image/png"]
#     max_size = 20 * 1024 * 1024  # 20 MB

#     # -----------------------------
#     # FILE TYPE VALIDATION
#     # -----------------------------
#     if file.content_type not in allowed_types:
#         raise HTTPException(
#             status_code=400,
#             detail="Only PDF and PNG files are allowed"
#         )

#     # -----------------------------
#     # FILE SIZE VALIDATION
#     # -----------------------------
#     if len(content) > max_size:
#         raise HTTPException(
#             status_code=400,
#             detail="File size exceeds 20MB limit"
#         )
def validate_file(file: UploadFile, content: bytes, db: Session):
    # -----------------------------
    # GET SETTINGS
    # -----------------------------
    config = db.query(models.SystemConfig).first()
    max_size = (config.max_file_size if config else 20) * 1024 * 1024

    # -----------------------------
    # VALIDATE USING FILENAME (NOT MIME)
    # -----------------------------
    filename = (file.filename or "").lower()

    if not filename.endswith((".pdf", ".png")):
        raise HTTPException(
            status_code=400,
            detail="Only PDF and PNG files are allowed"
        )

    # -----------------------------
    # SIZE VALIDATION
    # -----------------------------
    if len(content) > max_size:
        raise HTTPException(
            status_code=400,
            detail=f"File size exceeds {max_size // (1024*1024)}MB limit"
        )

@app.post("/extract")
async def extract_invoice(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    try:
        print("\n--- EXTRACTION START ---")

        content = await file.read()
        validate_file(file, content, db)
        if not content:
            raise HTTPException(status_code=400, detail="Empty file")

        print("File received:", file.filename)
        filename = file.filename.lower()
        extracted_data = []

        # -----------------------------
        # PDF SUPPORT
        # -----------------------------
        if filename.endswith(".pdf"):
            print("Processing PDF with PyMuPDF...")
            all_results = []

            doc = fitz.open(stream=content, filetype="pdf")

            for i, page in enumerate(doc):
                print(f"Page {i+1}")
                pix = page.get_pixmap()
                page_bytes = pix.tobytes("png")

                try:
                    result = extract_with_bedrock(page_bytes, "page.png", db)

                    if isinstance(result, list):
                        all_results.extend(result)
                    else:
                        all_results.append(result)

                except Exception as e:
                    print(f"❌ Failed on page {i+1}: {e}")

            extracted_data = [
                row for row in all_results
                if any(str(v).strip() for v in row.values())
            ]

        # -----------------------------
        # IMAGE
        # -----------------------------
        else:
            print("Processing Image...")
            extracted_data = extract_with_bedrock(content, file.filename, db)

        # -----------------------------
        # FALLBACK
        # -----------------------------
        if not extracted_data:
            extracted_data = [{
                "sn": "",
                "expense_name": "",
                "value_inr": "",
                "type": "",
                "invoice_number": "",
                "date": "",
                "purpose": "",
                "reimbursed": ""
            }]

        print("AI OUTPUT:", extracted_data)

        print("--- EXTRACTION END ---\n")

        return {
            "status": "success",
            "data": extracted_data
        }

    except Exception as e:
        print("❌ EXTRACTION ERROR:", str(e))
        raise HTTPException(status_code=500, detail=str(e))
    
@app.post("/save-expense")
async def save_expense(
    file: UploadFile = File(...),
    category_id: int = Form(...),
    data: str = Form(...),  # JSON string
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    try:
        # -----------------------------
        # VALIDATE CATEGORY
        # -----------------------------
        category = db.query(models.ExpenseCategory).filter(
            models.ExpenseCategory.id == category_id
        ).first()

        if not category:
            raise HTTPException(status_code=400, detail="Invalid category")

        # -----------------------------
        # PARSE DATA
        # -----------------------------
        parsed_data = json.loads(data)
        rows = parsed_data.get("data", [])

        if not rows:
            raise HTTPException(status_code=400, detail="No data provided")

        # -----------------------------
        # READ FILE
        # -----------------------------
        file_content = await file.read()
        validate_file(file, file_content, db)   # ✅ ADD THIS

        if not file_content:
            raise HTTPException(status_code=400, detail="Empty file")

        filename = file.filename or "file"

        # -----------------------------
        # BUILD S3 PATH
        # -----------------------------
        file_id = str(uuid.uuid4())
        now = datetime.utcnow()
        year = now.strftime("%Y")
        month = now.strftime("%B")

        employee_code = user.email

        file_key = f"{year}/{month}/{employee_code}/{category.name}/{file_id}_{filename}"

        file_url = None
        upload_status = "FAILED"

        # -----------------------------
        # TRY S3 UPLOAD
        # -----------------------------
        try:
            s3.put_object(
                Bucket=BUCKET_NAME,
                Key=file_key,
                Body=file_content
            )

            file_url = f"https://{BUCKET_NAME}.s3.{AWS_REGION}.amazonaws.com/{file_key}"
            upload_status = "SUCCESS"

        except Exception as e:
            print("❌ S3 UPLOAD FAILED:", str(e))

        # -----------------------------
        # SAVE TO DB
        # -----------------------------
        saved = []

        for row in rows:
            amount = row.get("value_inr") or 0
            description = row.get("expense_name") or "No description"

            try:
                amount = float(str(amount).replace(",", ""))
            except:
                amount = 0

            expense = models.Expense(
                user_id=user.id,
                category_id=category_id,
                amount=amount,
                description=description,
                file_url=file_url,              # ✅ S3 URL
                upload_status=upload_status,    # ✅ SUCCESS / FAILED
                extracted_data=json.dumps(row)
            )

            db.add(expense)
            saved.append(expense)

        db.commit()

        return {
            "message": "Saved with S3 handling",
            "count": len(saved),
            "file_url": file_url,
            "upload_status": upload_status
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
@app.post("/fields")
def create_field(
    data: FieldCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_admin)
):
    existing = db.query(models.FieldDefinition).filter(
        models.FieldDefinition.field_key == data.field_key
    ).first()

    if existing:
        raise HTTPException(400, "Field already exists")

    field = models.FieldDefinition(
        label=data.label,
        field_key=data.field_key,
        data_type=data.data_type,
        is_required=data.is_required,
        dropdown_options=json.dumps(data.dropdown_options) if data.dropdown_options else None
    )

    db.add(field)
    db.commit()
    db.refresh(field)

    return {"message": "Field created", "id": field.id}

@app.get("/fields")
def get_fields(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    fields = db.query(models.FieldDefinition).filter(
        models.FieldDefinition.is_active == True
    ).order_by(models.FieldDefinition.display_order).all()

    return [
        {
            "id": f.id,
            "label": f.label,
            "field_key": f.field_key,
            "data_type": f.data_type,
            "is_required": f.is_required,
            "dropdown_options": json.loads(f.dropdown_options) if f.dropdown_options else None
        }
        for f in fields
    ]
    
@app.patch("/fields/{field_id}/deactivate")
def deactivate_field(
    field_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_admin)
):
    field = db.query(models.FieldDefinition).filter(
        models.FieldDefinition.id == field_id
    ).first()

    if not field:
        raise HTTPException(404, "Field not found")

    field.is_active = False
    db.commit()

    return {"message": "Field deactivated"}



@app.patch("/expenses/{expense_id}/status")
def update_expense_status(
    expense_id: int,
    status: str,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    try:
        # -----------------------------
        # VALIDATE STATUS
        # -----------------------------
        allowed_status = ["PENDING", "CONFIRMED", "FLAGGED"]

        if status not in allowed_status:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid status. Allowed: {allowed_status}"
            )

        # -----------------------------
        # GET EXPENSE
        # -----------------------------
        expense = db.query(models.Expense).filter(
            models.Expense.id == expense_id
        ).first()

        if not expense:
            raise HTTPException(status_code=404, detail="Expense not found")

        # -----------------------------
        # PERMISSION CHECK
        # -----------------------------
        if user.role != "admin" and expense.user_id != user.id:
            raise HTTPException(status_code=403, detail="Not allowed")

        # -----------------------------
        # UPDATE STATUS
        # -----------------------------
        expense.status = status
        db.commit()

        return {
            "message": "Status updated successfully",
            "expense_id": expense.id,
            "new_status": expense.status
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
@app.post("/settings")
def update_settings(
    data: SystemConfigRequest,
    db: Session = Depends(get_db),
    user: models.User = Depends(require_admin)
):
    config = db.query(models.SystemConfig).first()

    if config:
        # update existing
        config.s3_bucket = data.s3_bucket
        config.aws_region = data.aws_region
        config.bedrock_model = data.bedrock_model
        config.bedrock_region = data.bedrock_region
        config.max_file_size = data.max_file_size
    else:
        # create new
        config = models.SystemConfig(
            s3_bucket=data.s3_bucket,
            aws_region=data.aws_region,
            bedrock_model=data.bedrock_model,
            bedrock_region=data.bedrock_region,
            max_file_size=data.max_file_size
        )
        db.add(config)

    db.commit()

    return {"message": "Settings saved successfully"}

@app.get("/settings")
def get_settings(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    config = db.query(models.SystemConfig).first()

    if not config:
        return {"message": "No settings configured"}

    return {
        "s3_bucket": config.s3_bucket,
        "aws_region": config.aws_region,
        "bedrock_model": config.bedrock_model,
        "bedrock_region": config.bedrock_region,
        "max_file_size": config.max_file_size
    }
    
    
@app.get("/export")
def export_expenses(
    format: str = "csv",   # csv or excel
    category_id: int = None,
    status: str = None,
    search: str = None,
    user_id: int = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    try:
        query = db.query(models.Expense)

        # -----------------------------
        # ROLE-BASED FILTER
        # -----------------------------
        if user.role == "user":
            query = query.filter(models.Expense.user_id == user.id)
        else:
            if user_id:
                query = query.filter(models.Expense.user_id == user_id)

        # -----------------------------
        # FILTERS
        # -----------------------------
        if category_id:
            query = query.filter(models.Expense.category_id == category_id)

        if status:
            query = query.filter(models.Expense.status == status)

        if search:
            query = query.filter(
                models.Expense.description.ilike(f"%{search}%") |
                models.Expense.extracted_data.ilike(f"%{search}%")
            )

        expenses = query.order_by(models.Expense.created_at.desc()).all()

        # -----------------------------
        # CONVERT TO DATAFRAME
        # -----------------------------
        rows = []
        for e in expenses:
            extracted = json.loads(e.extracted_data) if e.extracted_data else {}

            row = {
                "ID": e.id,
                "Amount": e.amount,
                "Description": e.description,
                "Category": e.category.name if e.category else None,
                "User ID": e.user_id,
                "Status": e.status,
                "Upload Status": e.upload_status,
                "Created At": e.created_at,
                "File URL": e.file_url
            }

            # 🔥 merge dynamic fields
            row.update(extracted)

            rows.append(row)

        df = pd.DataFrame(rows)

        # -----------------------------
        # CSV EXPORT
        # -----------------------------
        if format.lower() == "csv":
            stream = BytesIO()
            df.to_csv(stream, index=False, encoding="utf-8")
            stream.seek(0)

            return StreamingResponse(
                stream,
                media_type="text/csv",
                headers={"Content-Disposition": "attachment; filename=expenses.csv"}
            )

        # -----------------------------
        # EXCEL EXPORT
        # -----------------------------
        elif format.lower() == "excel":
            stream = BytesIO()

            with pd.ExcelWriter(stream, engine="openpyxl") as writer:
                df.to_excel(writer, index=False, sheet_name="Expenses")

                workbook = writer.book
                sheet = writer.sheets["Expenses"]

                # Header styling
                for cell in sheet[1]:
                    cell.font = cell.font.copy(bold=True)

                # Auto column width
                for column_cells in sheet.columns:
                    length = max(len(str(cell.value)) if cell.value else 0 for cell in column_cells)
                    sheet.column_dimensions[column_cells[0].column_letter].width = length + 2

            stream.seek(0)

            return StreamingResponse(
                stream,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": "attachment; filename=expenses.xlsx"}
            )

        else:
            raise HTTPException(status_code=400, detail="Invalid format. Use csv or excel")

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
@app.get("/export/csv")
def export_csv(
    category: str = None,
    status: str = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user)
):
    try:
        # -----------------------------
        # BUILD QUERY
        # -----------------------------
        query = db.query(models.Expense)

        if user.role != "admin":
            query = query.filter(models.Expense.user_id == user.id)

        if category:
            query = query.join(models.ExpenseCategory).filter(
                models.ExpenseCategory.name == category
            )

        if status:
            query = query.filter(models.Expense.status == status)

        expenses = query.all()

        # -----------------------------
        # CREATE CSV
        # -----------------------------
        output = StringIO()
        writer = csv.writer(output)

        # HEADER
        writer.writerow([
            "ID",
            "Amount",
            "Description",
            "Category",
            "User ID",
            "Status",
            "Upload Status",
            "Created At"
        ])

        # DATA
        for e in expenses:
            writer.writerow([
                e.id,
                e.amount,
                e.description,
                e.category.name if e.category else "",
                e.user_id,
                getattr(e, "status", ""),
                e.upload_status,
                e.created_at
            ])

        output.seek(0)

        return StreamingResponse(
            output,
            media_type="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=expenses.csv"
            }
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
@app.post("/fields/bulk")
def create_fields_bulk(
    data: list[FieldCreate],
    db: Session = Depends(get_db),
    user: models.User = Depends(require_admin)
):
    created = []

    for field_data in data:
        existing = db.query(models.FieldDefinition).filter(
            models.FieldDefinition.field_key == field_data.field_key
        ).first()

        if existing:
            continue  # skip duplicates

        field = models.FieldDefinition(
            label=field_data.label,
            field_key=field_data.field_key,
            data_type=field_data.data_type,
            is_required=field_data.is_required,
            dropdown_options=json.dumps(field_data.dropdown_options) if field_data.dropdown_options else None
        )

        db.add(field)
        created.append(field)

    db.commit()

    return {
        "message": "Fields created",
        "count": len(created)
    }