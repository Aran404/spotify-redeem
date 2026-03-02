## Base URL

```

[http://localhost:6913](http://localhost:6913)

````

---

## Endpoint

### POST `/redeem`

Redeems a Spotify premium code for a given account.

---

## Request

**Content-Type:** `application/json`

### Body

```json
{
  "email": "user@email.com",
  "password": "password123",
  "code": "SPOTIFYCODE123",
  "proxy": "host:port:username:password"
}
````

---

## Success Response

```json
{
  "request_id": "uuid",
  "success": true,
  "message": "Premium code redeemed",
  "duration": 4.27
}
```

## Error Response

### Validation Error

```json
{
  "error": "email is required"
}
```

Status: `400`

---

### Execution Error

```json
{
  "request_id": "uuid",
  "success": false,
  "message": "Login failed"
}
```

Status: `200`

---
