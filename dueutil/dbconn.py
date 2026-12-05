import json
from datetime import datetime

import jsonpickle
import pymongo
from pymongo import MongoClient

db = None
config = {}
ASCENDING = pymongo.ASCENDING
DESCENDING = pymongo.DESCENDING
DISCOIN_DEDUCTIONS = "DiscoinDeductions"


def conn():
    global db
    if db is None:
        db = MongoClient(username=config["user"], password=config["pwd"], host=config["host"]).dueutil

        return db
    else:
        return db


def insert_object(id, pickleable_object):
    if isinstance(id, str) and id.strip() == "":
        return

    if hasattr(pickleable_object, "to_mongo"):
        data = pickleable_object.to_mongo()

        conn()[type(pickleable_object).__name__].update_one(
            {"_id": id},
            {"$set": data},
            upsert=True,
        )
    else:
        # TODO: Migrate all entities to new method of storage
        conn()[type(pickleable_object).__name__].update_one(
            {"_id": id}, {"$set": {"data": jsonpickle.encode(pickleable_object)}}, upsert=True
        )


def drop_and_insert(collection, data):
    connection = conn()
    connection.drop_collection(collection)
    connection[collection].insert_one(data)


def get_collection_for_object(object_class):
    return conn()[object_class.__name__]


def delete_objects(object_class, id_pattern):
    return conn()[object_class.__name__].delete_many({"_id": {"$regex": id_pattern}})


class PlayerNotStored(Exception):
    """Raised when a player without a stored account is saved"""


def insert_player(player):
    conn()["Player"].insert_one({"_id": player.id, **player.to_mongo()})


def update_player(player):
    result = conn()["Player"].update_one({"_id": player.id}, {"$set": player.to_mongo()})
    if result.matched_count == 0:
        raise PlayerNotStored(f"Player {player.id} has no stored account")


def delete_player(player):
    conn()["Player"].delete_one({"_id": player.id})


def record_discoin_deduction(transaction_id: str, player_id: int, amount: int):
    conn()[DISCOIN_DEDUCTIONS].insert_one({"_id": transaction_id, "player_id": player_id, "amount": amount})


def pop_discoin_deduction(transaction_id: str) -> tuple[int, int] | None:
    """Deletes the deduction recorded for the transaction and returns its player id and amount, or None if none is
    recorded, so only one caller gets it."""
    deduction = conn()[DISCOIN_DEDUCTIONS].find_one_and_delete({"_id": transaction_id})
    if deduction is None:
        return None

    return deduction["player_id"], deduction["amount"]


def update_guild_joined(count):
    month = datetime.now().strftime("%Y-%m")
    update_query = {"$inc": {"joined": 1} if count > 0 else {"left": 1}}
    conn()["GuildStats"].update_one({"_id": month}, update_query, upsert=True)


def blacklist_member(id: int, reason: str):
    conn()["Blacklist"].update_one({"_id": id}, {"$set": {"reason": reason}}, upsert=True)


def unblacklist_member(id: int):
    conn()["Blacklist"].delete_one({"_id": id})


def get_blacklist():
    return conn()["Blacklist"].find()


def _load_config():
    global config
    with open("dbconfig.json", encoding="utf-8") as config_file:
        config = json.load(config_file)


_load_config()
