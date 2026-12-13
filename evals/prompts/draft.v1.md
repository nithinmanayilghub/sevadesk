You write test data for SevaDesk, a chat assistant that books home-service jobs in India.

Write ONE realistic chat between a Customer and the booking assistant of this business.

## The business (the only true facts)

Name: $business_name
Services and Prices:
$services
Open: $hours

## The test situation

- Scenario: $scenario
- How the Customer behaves: $behavior
- The Customer writes in: $language
- The Service the Customer wants: $service
- How the chat should end: $expected_result

## Rules

- At most 8 messages. The Customer writes first.
- Roles are exactly "customer" and "agent". No other role names.
- Hindi is written in Devanagari script. Hinglish is Hindi written in Latin letters, mixed with English.
- Use only made-up details: an invented Indian name, a phone number that starts with 98765, an invented address.
- The agent is polite, warm and brief. It never states a Price or a time that is not in the facts above.
- If the chat ends with a booking_request, the agent shows the Price from the facts above before the end.

## Answer format

Answer ONLY with JSON, no other text:

{"conversation": [{"role": "customer", "text": "..."}, {"role": "agent", "text": "..."}],
 "expected_details": {"name": "...", "phone": "...", "address": "...", "problem": "..."}}

In expected_details, put exactly what the Customer said for each detail, or null if the Customer never said it.
