# 💳 SplitMate Backend - Group Expense & Debt Settlement Microservice

Node.js / Express microservice responsible for user profiles, trip groups, multi-payer expense recording, exact/custom splitting, and mathematical $N \times N$ matrix debt simplification.

---

## 📂 Folder Structure

```
splitmate-backend/
├── controllers/
│   ├── tripController.js    # Expense logging, multi-payer deduplication, balance matrix calculation
│   ├── friendController.js  # Friend requests (send/accept/decline) & friend net balances
│   └── userController.js    # User sync & profile management
├── middlewares/
│   └── authMiddleware.js    # Clerk JWT verification & internal service auth
├── models/
│   ├── Trip.js              # Trip schema (members, expenses, balanceMatrix, attachedPlan)
│   ├── User.js              # User schema (clerkId, username, name, email)
│   └── FriendRequest.js     # Friend request relations schema
├── routes/
│   ├── tripRoutes.js        # /api/trips endpoints
│   ├── friendRoutes.js      # /api/friends endpoints
│   └── userRoutes.js        # /api/users endpoints
├── server.js                # Express entry point & MongoDB connection
├── .env.example             # Environment template
└── package.json             # NPM dependencies
```

---

## 🧮 Mathematical Matrix Balance Algorithm

The debt matrix is an $N \times N$ 2D array where:
- `matrix[i][j] > 0`: Member $i$ owes Member $j$ that amount.
- `matrix[i][j] < 0`: Member $i$ gets that amount from Member $j$.
- `matrix[i][i] = 0`: Diagonal is always 0.

Whenever an expense is added, edited, or deleted:
1. Each member's net paid vs net share is calculated.
2. Debt is netted between each pair $(i, j)$: $\text{matrix}[i][j] = -\text{matrix}[j][i]$.
3. Payers and custom splits are automatically consolidated to prevent repeated/duplicate entries.

---

## 🚀 Setup & Local Development

1. Install dependencies:
   ```bash
   npm install
   ```
2. Configure `.env`:
   ```env
   PORT=5000
   MONGO_URI=mongodb+srv://...
   JWT_SECRET=your_secret
   CLERK_SECRET_KEY=sk_test_...
   FRONTEND_URL=http://localhost:5173
   ```
3. Run server:
   ```bash
   node server.js
   ```


## Debt simplification (`controllers/settlement.js`)

`GET /api/trips/:tripId/settlements[?mode=optimal]`

1. Build the debt graph from the expenses as an edge list in integer paise (V = members, E = debt edges).
2. Net every member in one pass over the edges: O(E). Cycles such as A->B->C->A cancel here.
3. Pair debtors and creditors with equal amounts through a hash map, then settle the rest with two pointers: O(V).

Total O(V + E), at most V - 1 transfers. Finding the true minimum is NP-hard (it contains
subset-sum); `mode=optimal` runs an exact bitmask DP over zero-sum groups for up to 16 people.
The response includes `stats.pairwiseDebts` (what the N x N matrix shows) and `reductionPercent`.

```
npm test                    # unit tests for the settlement algorithms
npm run bench:settlements   # reduction on simulated trips (about 80% at 10 people, 90% at 20)
```

Expense writes use Mongoose optimistic concurrency with retry, so two people adding expenses
at the same moment never overwrite each other.
