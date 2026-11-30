# assistant-backend/auth.py
# Identity is verified in clerk_auth.py; this module only loads the profile.
from typing import Optional, Dict, Any
from bson import ObjectId
from pymongo import MongoClient
from config import MONGO_URI

# Cached Mongo client for auth profile lookups
_auth_client = None
_auth_db = None
if MONGO_URI:
    try:
        _auth_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=4000)
        _auth_db = _auth_client["test"]
    except Exception:
        pass

def get_authenticated_user_profile(user_id: str) -> Dict[str, Any]:
    """
    Looks up the verified user's name, username, email and Mongo id.
    `user_id` must come from clerk_auth.verify_token (the signed `sub` claim).
    """

    default_profile = {
        "user_id": user_id,
        "name": "Authenticated User",
        "username": "user",
        "email": ""
    }

    if _auth_db is None or not user_id:
        return default_profile

    try:
        query_conditions = [{"clerkId": user_id}]
        if ObjectId.is_valid(user_id):
            query_conditions.append({"_id": ObjectId(user_id)})
            
        doc = _auth_db["users"].find_one({"$or": query_conditions})
        if doc:
            return {
                "user_id": user_id,
                "db_id": str(doc.get("_id")),
                "name": doc.get("name") or doc.get("username") or "User",
                "username": doc.get("username") or "user",
                "email": doc.get("email") or ""
            }
    except Exception as e:
        print("Error fetching user profile:", e)

    return default_profile
