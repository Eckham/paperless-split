// Shared texts about the scanner for "New batch", the scan view and the settings.

import { statusBadge } from './dom.js';
import { t } from './i18n.js';

const FEEDER = ['loaded', 'empty', 'jam', 'open', 'running'];

export function feederText(feeder) {
  return t(`scanner.feeder.${FEEDER.includes(feeder) ? feeder : 'unknown'}`);
}

/** Badge for the state of the device. scanningHere: the scanner is currently running for the batch shown. */
export function deviceBadge(device, scanningHere = false) {
  if (scanningHere) return statusBadge('running', t('scanner.scanning_now'), 'running');
  if (!device) return statusBadge('quiet', t('scanner.being_checked'));
  if (!device.reachable) return statusBadge('error', t('scanner.not_reachable'), 'cross');
  if (!device.ready || device.scanning_batch) return statusBadge('running', t('scanner.busy'), 'running');
  return statusBadge('good', t('scanner.ready'), 'tick');
}
