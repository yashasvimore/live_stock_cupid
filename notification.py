import requests

topic = "cupid_alerts"

url = f"https://ntfy.sh/{topic}"

def send_notification(message):
    headers = {"Title": "Cupid Alert", "Priority": "High"}
    data = message
    response = requests.post(url, headers=headers, data=data)
    return (response.status_code)
