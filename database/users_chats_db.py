# https://github.com/odysseusmax/animated-lamp/blob/master/bot/database/database.py
import motor.motor_asyncio
from info import DATABASE_NAME, DATABASE_URI, IMDB, IMDB_TEMPLATE, MELCOW_NEW_USERS, P_TTI_SHOW_OFF, SINGLE_BUTTON, SPELL_CHECK_REPLY, PROTECT_CONTENT, AUTO_DELETE, MAX_BTN, AUTO_FFILTER, SHORTLINK_API, SHORTLINK_URL, IS_SHORTLINK, TUTORIAL, IS_TUTORIAL
import datetime
import random
import string
import pytz

class Database:
    
    def __init__(self, uri, database_name):
        self._client = motor.motor_asyncio.AsyncIOMotorClient(uri)
        self.db = self._client[database_name]
        self.col = self.db.users
        self.grp = self.db.groups
        self.users = self.db.uersz
        self.req = self.db.requests
        self.plans = self.db.plans
        self.payments = self.db.payments
        self.counters = self.db.counters
        self.bsettings = self.db.bot_settings
        
    async def find_join_req(self, id):
        return bool(await self.req.find_one({'id': id}))
        
    async def add_join_req(self, id):
        await self.req.insert_one({'id': id})
    async def del_join_req(self):
        await self.req.drop()

    def new_user(self, id, name):
        return dict(
            id = id,
            name = name,
            ban_status=dict(
                is_banned=False,
                ban_reason="",
            ),
        )


    def new_group(self, id, title):
        return dict(
            id = id,
            title = title,
            chat_status=dict(
                is_disabled=False,
                reason="",
            ),
        )
    
    async def add_user(self, id, name):
        user = self.new_user(id, name)
        await self.col.insert_one(user)
    
    async def is_user_exist(self, id):
        user = await self.col.find_one({'id':int(id)})
        return bool(user)
    
    async def total_users_count(self):
        count = await self.col.count_documents({})
        return count
    
    async def remove_ban(self, id):
        ban_status = dict(
            is_banned=False,
            ban_reason=''
        )
        await self.col.update_one({'id': id}, {'$set': {'ban_status': ban_status}})
    
    async def ban_user(self, user_id, ban_reason="No Reason"):
        ban_status = dict(
            is_banned=True,
            ban_reason=ban_reason
        )
        await self.col.update_one({'id': user_id}, {'$set': {'ban_status': ban_status}})

    async def get_ban_status(self, id):
        default = dict(
            is_banned=False,
            ban_reason=''
        )
        user = await self.col.find_one({'id':int(id)})
        if not user:
            return default
        return user.get('ban_status', default)

    async def get_all_users(self):
        return self.col.find({})
    

    async def delete_user(self, user_id):
        await self.col.delete_many({'id': int(user_id)})


    async def get_banned(self):
        users = self.col.find({'ban_status.is_banned': True})
        chats = self.grp.find({'chat_status.is_disabled': True})
        b_chats = [chat['id'] async for chat in chats]
        b_users = [user['id'] async for user in users]
        return b_users, b_chats
    


    async def add_chat(self, chat, title):
        chat = self.new_group(chat, title)
        await self.grp.insert_one(chat)
    

    async def get_chat(self, chat):
        chat = await self.grp.find_one({'id':int(chat)})
        return False if not chat else chat.get('chat_status')
    

    async def re_enable_chat(self, id):
        chat_status=dict(
            is_disabled=False,
            reason="",
            )
        await self.grp.update_one({'id': int(id)}, {'$set': {'chat_status': chat_status}})
        
    async def update_settings(self, id, settings):
        await self.grp.update_one({'id': int(id)}, {'$set': {'settings': settings}})
        
    
    async def get_settings(self, id):
        default = {
            'button': SINGLE_BUTTON,
            'botpm': P_TTI_SHOW_OFF,
            'file_secure': PROTECT_CONTENT,
            'imdb': IMDB,
            'spell_check': SPELL_CHECK_REPLY,
            'welcome': MELCOW_NEW_USERS,
            'auto_delete': AUTO_DELETE,
            'auto_ffilter': AUTO_FFILTER,
            'max_btn': MAX_BTN,
            'template': IMDB_TEMPLATE,
            'shortlink': SHORTLINK_URL,
            'shortlink_api': SHORTLINK_API,
            'is_shortlink': IS_SHORTLINK,
            'tutorial': TUTORIAL,
            'is_tutorial': IS_TUTORIAL
        }
        chat = await self.grp.find_one({'id':int(id)})
        if chat:
            return chat.get('settings', default)
        return default
    

    async def disable_chat(self, chat, reason="No Reason"):
        chat_status=dict(
            is_disabled=True,
            reason=reason,
            )
        await self.grp.update_one({'id': int(chat)}, {'$set': {'chat_status': chat_status}})
    

    async def total_chat_count(self):
        count = await self.grp.count_documents({})
        return count
    

    async def get_all_chats(self):
        return self.grp.find({})


    async def get_db_size(self):
        return (await self.db.command("dbstats"))['dataSize']

    async def get_user(self, user_id):
        user_data = await self.users.find_one({"id": user_id})
        return user_data
    async def update_user(self, user_data):
        await self.users.update_one({"id": user_data["id"]}, {"$set": user_data}, upsert=True)

    async def has_premium_access(self, user_id):
        user_data = await self.get_user(user_id)
        if user_data:
            expiry_time = user_data.get("expiry_time")
            if isinstance(expiry_time, datetime.datetime) and datetime.datetime.utcnow() <= expiry_time:
                return True
        return False

    async def update_one(self, filter_query, update_data):
        try:
            # Assuming self.client and self.users are set up properly
            result = await self.users.update_one(filter_query, update_data)
            return result.matched_count == 1
        except Exception as e:
            print(f"Error updating document: {e}")
            return False

    async def get_expired(self, current_time):
        expired_users = []
        if data := self.users.find({"expiry_time": {"$lt": current_time}}):
            async for user in data:
                expired_users.append(user)
        return expired_users

    async def remove_premium_access(self, user_id):
        return await self.update_one(
            {"id": user_id}, {"$set": {"expiry_time": None}}
        )

    async def check_trial_status(self, user_id):
        user_data = await self.get_user(user_id)
        if user_data:
            return user_data.get("has_free_trial", False)
        return False

    async def give_free_trial(self, user_id):
        #await set_free_trial_status(user_id)
        user_id = user_id
        seconds = 5*60         
        expiry_time = datetime.datetime.utcnow() + datetime.timedelta(seconds=seconds)
        user_data = {"id": user_id, "expiry_time": expiry_time, "has_free_trial": True}
        await self.users.update_one({"id": user_id}, {"$set": user_data}, upsert=True)
        
    # ------------------------------------------------------------------
    # Premium plans, payments & payment settings
    # ------------------------------------------------------------------
    async def ensure_indexes(self):
        await self.plans.create_index("plan_id", unique=True)
        await self.payments.create_index("payment_id", unique=True)
        await self.payments.create_index([("user_id", 1), ("status", 1)])
        await self.payments.create_index("rp_link_id")
        await self.users.create_index("id")

    async def _next_id(self, name):
        doc = await self.counters.find_one_and_update(
            {"_id": name}, {"$inc": {"seq": 1}}, upsert=True, return_document=True)
        return doc["seq"]

    # ---- plans
    async def add_plan(self, name, price, days, features, description="", created_by=None):
        plan_id = str(await self._next_id("plan"))
        plan = dict(plan_id=plan_id, name=name, price=price, days=days, features=features,
                    description=description, active=True, created_by=created_by,
                    created_at=datetime.datetime.utcnow())
        await self.plans.insert_one(plan)
        return plan

    async def get_plan(self, plan_id):
        return await self.plans.find_one({"plan_id": str(plan_id)})

    async def get_plans(self, only_active=True):
        query = {"active": True} if only_active else {}
        return [p async for p in self.plans.find(query).sort("price", 1)]

    async def update_plan(self, plan_id, fields):
        res = await self.plans.update_one({"plan_id": str(plan_id)}, {"$set": fields})
        return res.matched_count == 1

    async def delete_plan(self, plan_id):
        res = await self.plans.delete_one({"plan_id": str(plan_id)})
        return res.deleted_count == 1

    # ---- payment settings (UPI id, QR, notes) editable by owner from Telegram
    async def get_payment_settings(self):
        return await self.bsettings.find_one({"_id": "payment"}) or {}

    async def set_payment_setting(self, key, value):
        await self.bsettings.update_one({"_id": "payment"}, {"$set": {key: value}}, upsert=True)

    # ---- payments
    @staticmethod
    def _new_payment_id():
        return "PAY" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))

    async def create_payment(self, user_id, user_name, plan, method):
        now = datetime.datetime.utcnow()
        pay = dict(payment_id=self._new_payment_id(), user_id=user_id, user_name=user_name,
                   plan_id=plan["plan_id"], plan_name=plan["name"], amount=plan["price"],
                   days=plan["days"], method=method, status="created",
                   created_at=now, updated_at=now)
        await self.payments.insert_one(pay)
        return pay

    async def get_payment(self, payment_id):
        return await self.payments.find_one({"payment_id": payment_id})

    async def update_payment(self, payment_id, fields):
        fields["updated_at"] = datetime.datetime.utcnow()
        await self.payments.update_one({"payment_id": payment_id}, {"$set": fields})

    async def transition_payment(self, payment_id, from_statuses, to_status, extra=None):
        """Atomically move a payment to a new status. Returns the updated doc, or None if it
        was not in one of `from_statuses` (prevents double approval / double activation)."""
        fields = {"status": to_status, "updated_at": datetime.datetime.utcnow()}
        fields.update(extra or {})
        return await self.payments.find_one_and_update(
            {"payment_id": payment_id, "status": {"$in": list(from_statuses)}},
            {"$set": fields}, return_document=True)

    async def get_awaiting_proof(self, user_id):
        cutoff = datetime.datetime.utcnow() - datetime.timedelta(hours=6)
        return await self.payments.find_one(
            {"user_id": user_id, "status": "awaiting_proof", "updated_at": {"$gte": cutoff}},
            sort=[("updated_at", -1)])

    async def get_pending_payments(self, limit=20):
        return [p async for p in self.payments.find({"status": "pending"}).sort("created_at", 1).limit(limit)]

    async def get_user_payments(self, user_id, limit=10):
        return [p async for p in self.payments.find({"user_id": user_id, "status": {"$ne": "created"}})
                .sort("created_at", -1).limit(limit)]

    async def activate_premium(self, user_id, days, plan_name=None):
        """Give / extend premium. If the user is still premium the new days are added on top."""
        now = datetime.datetime.utcnow()
        user = await self.get_user(user_id)
        base = now
        if user and isinstance(user.get("expiry_time"), datetime.datetime) and user["expiry_time"] > now:
            base = user["expiry_time"]
        expiry = base + datetime.timedelta(days=days)
        await self.users.update_one(
            {"id": user_id},
            {"$set": {"id": user_id, "expiry_time": expiry, "plan_name": plan_name, "reminded_for": None}},
            upsert=True)
        return expiry

    async def sales_stats(self):
        now = datetime.datetime.utcnow()
        out = {}
        for label, delta in (("today", 1), ("7d", 7), ("30d", 30), ("all", None)):
            match = {"status": "approved"}
            if delta:
                match["updated_at"] = {"$gte": now - datetime.timedelta(days=delta)}
            cur = self.payments.aggregate([
                {"$match": match},
                {"$group": {"_id": None, "count": {"$sum": 1}, "revenue": {"$sum": "$amount"}}}])
            row = [r async for r in cur]
            out[label] = (row[0]["count"], row[0]["revenue"]) if row else (0, 0)
        by_plan = self.payments.aggregate([
            {"$match": {"status": "approved"}},
            {"$group": {"_id": "$plan_name", "count": {"$sum": 1}, "revenue": {"$sum": "$amount"}}},
            {"$sort": {"revenue": -1}}])
        out["by_plan"] = [r async for r in by_plan]
        out["pending"] = await self.payments.count_documents({"status": "pending"})
        out["premium_active"] = await self.users.count_documents({"expiry_time": {"$gt": now}})
        return out

    async def users_expiring_between(self, start, end):
        return [u async for u in self.users.find({"expiry_time": {"$gt": start, "$lte": end}})]

    async def users_expired(self, now):
        return [u async for u in self.users.find({"expiry_time": {"$ne": None, "$lt": now}})]

db = Database(DATABASE_URI, DATABASE_NAME)
