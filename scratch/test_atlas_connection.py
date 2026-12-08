import os
import sys
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

uri = os.getenv("MONGODB_URI", "")
db_name = os.getenv("MONGODB_DATABASE", "image_search_db")
coll_name = os.getenv("MONGODB_COLLECTION", "Image_Search")

print("==================================================")
print(" TESTING MONGODB ATLAS CLOUD CONNECTION")
# Mask password in console output
masked_uri = uri
if "@" in uri and "://" in uri:
    prefix = uri.split("://")[0]
    rest = uri.split("://")[1]
    if "@" in rest:
        creds, host = rest.split("@", 1)
        user = creds.split(":")[0] if ":" in creds else creds
        masked_uri = f"{prefix}://{user}:******@{host}"
print(f" Target URI : {masked_uri}")
print(f" Database   : {db_name}")
print(f" Collection : {coll_name}")
print("==================================================")

if "<db_password>" in uri:
    print("\n⚠️  Notice: The placeholder '<db_password>' has not been replaced with your actual password yet.")
    sys.exit(1)

try:
    client = MongoClient(uri, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000)
    client.admin.command("ping")
    print("\n✓ SUCCESS: Successfully connected to MongoDB Atlas!")
    
    db = client[db_name]
    coll = db[coll_name]
    doc_count = coll.count_documents({})
    print(f"✓ Connected to database '{db_name}'")
    print(f"✓ Collection '{coll_name}' is accessible (contains {doc_count} documents)")
except Exception as e:
    print(f"\n❌ Connection Failed: {e}")
    print("\nCommon Atlas fixes:")
    print(" 1. Check if your password is correct and URL-encoded if it contains special characters (@, #, %, etc.).")
    print(" 2. Ensure your IP address is whitelisted in MongoDB Atlas -> Network Access (Add IP -> '0.0.0.0/0' or current IP).")
