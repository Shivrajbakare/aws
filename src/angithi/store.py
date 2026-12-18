"""Persistence. DynamoStore is used on AWS; MemoryStore is used in tests.

Single-table layout (partition key `pk`):
  HH#<household_id>  -> household settings and check-in state
  CHAT#<chat_id>     -> which household and role a Telegram chat belongs to
"""
import copy
from decimal import Decimal

FAMILY_LIMIT = 5


def _plain(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


class DynamoStore:
    def __init__(self, table_name):
        import boto3

        self.table = boto3.resource("dynamodb").Table(table_name)

    def _get(self, pk):
        item = self.table.get_item(Key={"pk": pk}).get("Item")
        if not item:
            return None
        item = _plain(item)
        item.pop("pk")
        return item

    def get(self, hid):
        return self._get(f"HH#{hid}")

    def create(self, hh):
        self.table.put_item(Item={"pk": f"HH#{hh['id']}", **hh}, ConditionExpression="attribute_not_exists(pk)")

    def update(self, hid, **fields):
        sets, removes, names, values = [], [], {}, {}
        for i, (key, value) in enumerate(fields.items()):
            names[f"#f{i}"] = key
            if value is None:
                removes.append(f"#f{i}")
            else:
                sets.append(f"#f{i} = :v{i}")
                values[f":v{i}"] = value
        expression = ""
        if sets:
            expression += "SET " + ", ".join(sets)
        if removes:
            expression += " REMOVE " + ", ".join(removes)
        kwargs = {
            "Key": {"pk": f"HH#{hid}"},
            "UpdateExpression": expression.strip(),
            "ExpressionAttributeNames": names,
            "ConditionExpression": "attribute_exists(pk)",
        }
        if values:
            kwargs["ExpressionAttributeValues"] = values
        self.table.update_item(**kwargs)

    def add_family_chat(self, hid, chat_id):
        from botocore.exceptions import ClientError

        try:
            self.table.update_item(
                Key={"pk": f"HH#{hid}"},
                UpdateExpression="SET family_chat_ids = list_append(if_not_exists(family_chat_ids, :empty), :new)",
                ConditionExpression=(
                    "attribute_exists(pk) AND (attribute_not_exists(family_chat_ids) "
                    "OR (NOT contains(family_chat_ids, :cid) AND size(family_chat_ids) < :limit))"
                ),
                ExpressionAttributeValues={":empty": [], ":new": [chat_id], ":cid": chat_id, ":limit": FAMILY_LIMIT},
            )
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def all_households(self):
        kwargs = {
            "FilterExpression": "begins_with(pk, :prefix)",
            "ExpressionAttributeValues": {":prefix": "HH#"},
        }
        while True:
            page = self.table.scan(**kwargs)
            for item in page.get("Items", []):
                item = _plain(item)
                item.pop("pk")
                yield item
            if "LastEvaluatedKey" not in page:
                return
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def link_chat(self, chat_id, hid, role):
        self.table.put_item(Item={"pk": f"CHAT#{chat_id}", "household_id": hid, "role": role})

    def chat(self, chat_id):
        return self._get(f"CHAT#{chat_id}")


class MemoryStore:
    def __init__(self):
        self.households = {}
        self.chats = {}

    def get(self, hid):
        return copy.deepcopy(self.households.get(hid))

    def create(self, hh):
        assert hh["id"] not in self.households
        self.households[hh["id"]] = copy.deepcopy(hh)

    def update(self, hid, **fields):
        hh = self.households[hid]
        for key, value in fields.items():
            if value is None:
                hh.pop(key, None)
            else:
                hh[key] = copy.deepcopy(value)

    def add_family_chat(self, hid, chat_id):
        family = self.households[hid].setdefault("family_chat_ids", [])
        if chat_id in family or len(family) >= FAMILY_LIMIT:
            return False
        family.append(chat_id)
        return True

    def all_households(self):
        return [copy.deepcopy(hh) for hh in self.households.values()]

    def link_chat(self, chat_id, hid, role):
        self.chats[chat_id] = {"household_id": hid, "role": role}

    def chat(self, chat_id):
        return copy.deepcopy(self.chats.get(chat_id))
