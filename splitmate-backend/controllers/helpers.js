// splitmate-backend/controllers/helpers.js
const Trip = require('../models/Trip');

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function sendError(res, error) {
  if (error instanceof HttpError) {
    return res.status(error.status).json({ message: error.message });
  }
  if (error && error.name === 'VersionError') {
    return res.status(409).json({ message: "This trip was changed by someone else at the same time. Please retry." });
  }
  if (error && error.name === 'CastError') {
    return res.status(400).json({ message: "Invalid id" });
  }
  return res.status(500).json({ message: error?.message || 'Internal error' });
}

function idString(ref) {
  return String(ref?._id || ref);
}

// User input is placed inside a RegExp for case-insensitive lookups, so escape it.
function escapeRegex(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function exactCaseInsensitive(values) {
  return values.map(v => new RegExp(`^${escapeRegex(v)}$`, 'i'));
}

// Read-modify-write on a Trip with optimistic concurrency. The Trip schema sets
// `optimisticConcurrency`, so save() throws VersionError if another request saved
// the same trip in between. On conflict the trip is re-read and the mutation is
// applied again, so two people adding expenses at once never lose an update.
async function mutateTripWithRetry(tripId, mutate, attempts = 3) {
  for (let attempt = 1; ; attempt++) {
    const trip = await Trip.findById(tripId);
    if (!trip) throw new HttpError(404, "Trip not found");
    const result = await mutate(trip);
    try {
      await trip.save();
      return { trip, result };
    } catch (error) {
      if (error.name === 'VersionError' && attempt < attempts) continue;
      throw error;
    }
  }
}

async function loadTripForMember(tripId, userId, populate) {
  let query = Trip.findById(tripId);
  if (populate) query = query.populate(populate);
  const trip = await query;
  if (!trip) throw new HttpError(404, "Trip not found");
  if (!trip.members.some(m => idString(m) === String(userId))) {
    throw new HttpError(403, "You are not part of this trip");
  }
  return trip;
}

module.exports = {
  HttpError,
  sendError,
  idString,
  escapeRegex,
  exactCaseInsensitive,
  mutateTripWithRetry,
  loadTripForMember
};
