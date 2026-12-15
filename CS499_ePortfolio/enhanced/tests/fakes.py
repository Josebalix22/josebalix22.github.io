"""A minimal stand-in for a boto3 DynamoDB Table, used so tests run without AWS or boto3.

It models only what the store relies on: conditional put, overwrite put, query on
the table and on the category GSI, inclusive BETWEEN ranges, and pagination.
Items that lack categorySlug are absent from the GSI (a sparse index), like the real thing.
"""


class FakeClientError(Exception):
    """Shaped like botocore.exceptions.ClientError (has .response['Error']['Code'])."""

    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeTable:
    def __init__(self, page_size=None):
        self.items = {}            # (deviceId, timestamp) -> item
        self.put_calls = []        # (Item, ConditionExpression)
        self.query_calls = []      # kwargs of every query
        self.page_size = page_size
        self.fail_with = None      # set to an exception to simulate an outage

    def put_item(self, Item, ConditionExpression=None):
        self.put_calls.append((Item, ConditionExpression))
        if self.fail_with:
            raise self.fail_with
        key = (Item["deviceId"], Item["timestamp"])
        if ConditionExpression == "attribute_not_exists(deviceId)" and key in self.items:
            raise FakeClientError("ConditionalCheckFailedException")
        self.items[key] = dict(Item)

    def query(self, KeyConditionExpression, ExpressionAttributeValues, IndexName=None,
              ExpressionAttributeNames=None, ExclusiveStartKey=None):
        self.query_calls.append({
            "IndexName": IndexName,
            "KeyConditionExpression": KeyConditionExpression,
            "ExpressionAttributeNames": ExpressionAttributeNames,
            "ExpressionAttributeValues": dict(ExpressionAttributeValues),
        })
        if self.fail_with:
            raise self.fail_with
        v = ExpressionAttributeValues
        if IndexName:
            rows = [i for i in self.items.values()
                    if i.get("categorySlug") == v[":c"] and v[":s"] <= i["created_at"] <= v[":e"]]
            rows.sort(key=lambda i: (i["created_at"], i["deviceId"], i["timestamp"]))
        else:
            rows = [i for (d, t), i in self.items.items()
                    if d == v[":d"] and v[":s"] <= t <= v[":e"]]
            rows.sort(key=lambda i: i["timestamp"])
        start = (ExclusiveStartKey or {}).get("offset", 0)
        if self.page_size:
            page = rows[start:start + self.page_size]
            more = start + self.page_size < len(rows)
            response = {"Items": [dict(i) for i in page]}
            if more:
                response["LastEvaluatedKey"] = {"offset": start + self.page_size}
            return response
        return {"Items": [dict(i) for i in rows[start:]]}
