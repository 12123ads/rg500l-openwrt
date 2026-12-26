'use strict';

import { readfile } from 'fs';
import { cursor } from 'uci';

export const directory = '/tmp/rg500l/ap-status';

export function address() {
	return cursor().get('rg_ap_status', 'ap', 'address') || '';
}

export function uptime() {
	return int(split(readfile('/proc/uptime'), ' ')[0]);
}
