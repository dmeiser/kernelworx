export const util = {
  dynamodb: {
    toMapValues: (obj) => obj,
  },
  time: {
    nowISO8601: () => '2024-01-01T00:00:00Z',
    nowEpochSeconds: () => 1704067200,
    epochMilliSecondsToISO8601: (ms) => {
      const iso = new Date(ms).toISOString();
      return ms % 1000 === 0 ? iso.replace('.000Z', 'Z') : iso;
    },
    parseISO8601ToEpochMilliSeconds: (str) => {
      if (typeof str !== 'string') return null;
      let s = str;
      if (!s.endsWith('Z') && !s.includes('+') && s.lastIndexOf('-') <= 10) {
        s = s + 'Z';
      }
      const ms = Date.parse(s);
      return isNaN(ms) ? null : ms;
    },
  },
  autoId: () => 'auto-generated-id',
  appendError: (message, type, data, errorInfo) => {
    appendedErrors.push({ message, type, data, errorInfo });
  },
  error: (message, type, data, errorInfo) => {
    const error = new Error(`${type}: ${message}`);
    error.errorInfo = errorInfo;
    throw error;
  },
};

const appendedErrors = [];

export function appendedErrorsList() {
  return appendedErrors.slice();
}

export function resetAppendedErrors() {
  appendedErrors.length = 0;
}

export const runtime = {
  earlyReturn: (value) => value,
};

