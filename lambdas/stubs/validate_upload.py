def lambda_handler(event, context):
    return {**event, "form_id": event.get("form_id", "TEST-001"), "valid": True}
