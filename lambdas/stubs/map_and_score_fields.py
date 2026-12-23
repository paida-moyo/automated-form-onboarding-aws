def lambda_handler(event, context):
    return {**event, "fields": {"tntNumber":"1234567890"},
            "minConfidence": event.get("minConfidence", 0.95)}
