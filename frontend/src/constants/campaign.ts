export const UNIT_TYPES = [
  { value: '', label: 'None' },
  { value: 'Pack', label: 'Pack (Cub Scouts)' },
  { value: 'Troop', label: 'Troop (Scouts BSA)' },
  { value: 'Crew', label: 'Crew (Venturing)' },
  { value: 'Ship', label: 'Ship (Sea Scouts)' },
  { value: 'Post', label: 'Post (Exploring)' },
  { value: 'Club', label: 'Club (Exploring)' },
];

export const US_STATES = [
  'AL',
  'AK',
  'AZ',
  'AR',
  'CA',
  'CO',
  'CT',
  'DE',
  'FL',
  'GA',
  'HI',
  'ID',
  'IL',
  'IN',
  'IA',
  'KS',
  'KY',
  'LA',
  'ME',
  'MD',
  'MA',
  'MI',
  'MN',
  'MS',
  'MO',
  'MT',
  'NE',
  'NV',
  'NH',
  'NJ',
  'NM',
  'NY',
  'NC',
  'ND',
  'OH',
  'OK',
  'OR',
  'PA',
  'RI',
  'SC',
  'SD',
  'TN',
  'TX',
  'UT',
  'VT',
  'VA',
  'WA',
  'WV',
  'WI',
  'WY',
  'DC',
];

export const CAMPAIGN_OPTIONS = ['Fall', 'Spring', 'Summer', 'Winter'];

export const CAMPAIGN_YEAR_MIN = 2020;

export const CAMPAIGN_YEAR_MAX = 2050;

export const isCampaignYearInRange = (year: number): boolean =>
  Number.isInteger(year) && year >= CAMPAIGN_YEAR_MIN && year <= CAMPAIGN_YEAR_MAX;
