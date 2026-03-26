from sqlalchemy import Column, Integer, String, DateTime, Boolean, ForeignKey, Text, Float
from database import Base
from sqlalchemy.orm import relationship
from datetime import datetime

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    email = Column(String, unique=True, index=True)
    password = Column(String)
    role = Column(String, default="user")  # user or admin
    reset_token = Column(String, nullable=True)
    reset_token_expiry = Column(DateTime, nullable=True)
    

class ExpenseCategory(Base):
    __tablename__ = "expense_categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)
    

class FieldDefinition(Base):
    __tablename__ = "field_definitions"

    id = Column(Integer, primary_key=True, index=True)

    label = Column(String, nullable=False)
    field_key = Column(String, unique=True, nullable=False)

    data_type = Column(String, nullable=False)  # text, number, date, dropdown
    is_required = Column(Boolean, default=False)

    dropdown_options = Column(Text, nullable=True)

    display_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)


class Expense(Base):
    __tablename__ = "expenses"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(Integer, ForeignKey("users.id"))
    category_id = Column(Integer, ForeignKey("expense_categories.id"))

    amount = Column(Float)
    description = Column(String)

    file_url = Column(String, nullable=True)  # for later (S3)
    upload_status = Column(String, default="SUCCESS")  # ✅ NEW
    extracted_data = Column(Text, nullable=True)  # for later (AI)
    
    status = Column(String, default="PENDING")

    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User")
    category = relationship("ExpenseCategory")
    

class SystemConfig(Base):
    __tablename__ = "system_config"

    id = Column(Integer, primary_key=True, index=True)

    s3_bucket = Column(String)
    aws_region = Column(String)

    bedrock_model = Column(String)
    bedrock_region = Column(String)

    max_file_size = Column(Integer, default=20)  # MB
    
    




