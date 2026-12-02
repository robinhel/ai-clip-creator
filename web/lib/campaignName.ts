/** General: läget utan riktig kampanj (profiles/_ingen.yaml). Samma som NO_CAMPAIGN i campaign/rules.py. */
export const NO_CAMPAIGN = "_ingen";

/** Kampanjens namn som Robin ser det: _ingen heter "General". */
export const campaignLabel = (name: string): string => (name === NO_CAMPAIGN ? "General" : name);

/** Falskt för General: den har ingen kampanjprofil att hämta (API:t svarar 404). */
export const hasCampaign = (name: string): boolean => name !== NO_CAMPAIGN;
