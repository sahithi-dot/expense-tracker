from passlib.context import CryptContext
from jose import jwt
from datetime import datetime, timedelta


pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

def hash_password(password: str):
    # safest handling
    password = str(password)
    password_bytes = password.encode("utf-8")[:72]  # trim at byte level
    safe_password = password_bytes.decode("utf-8", "ignore")
    
    return pwd_context.hash(safe_password)


def verify_password(plain_password: str, hashed_password: str):
    plain_password = str(plain_password)
    password_bytes = plain_password.encode("utf-8")[:72]
    safe_password = password_bytes.decode("utf-8", "ignore")

    return pwd_context.verify(safe_password, hashed_password)


SECRET_KEY = "my-super-secret-key-123456789"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60


def create_access_token(data: dict):
    to_encode = data.copy()
    
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    
    token = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return token