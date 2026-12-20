export const buildInfo = {
  version: __APP_VERSION__,
  commit: __GIT_COMMIT__,
  branch: __GIT_BRANCH__,
  buildTime: __BUILD_TIME__,
};

export const isDevelopment = (): boolean => {
  if (typeof window === 'undefined') {
    return false;
  }

  const hostname = window.location.hostname;
  const isLocalHost = hostname === 'localhost' || hostname === '127.0.0.1';
  const isDevSubdomain = hostname.startsWith('dev.') || hostname.includes('.dev.');

  return isLocalHost || isDevSubdomain;
};

export const getBuildTimeUTC = (): string => {
  const buildDate = new Date(buildInfo.buildTime);
  return buildDate
    .toISOString()
    .replace('T', ' ')
    .replace(/\.\d{3}Z$/, ' UTC');
};

export const getShortBuildTime = (): string => {
  const buildDate = new Date(buildInfo.buildTime);
  return buildDate.toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
};

export const getVersionString = (): string => {
  return `v${buildInfo.version} (${buildInfo.commit})`;
};

export const getDetailedBuildInfo = (): string => {
  return `Version: ${buildInfo.version}\nCommit: ${buildInfo.commit}\nBranch: ${buildInfo.branch}\nBuilt: ${getBuildTimeUTC()}`;
};
