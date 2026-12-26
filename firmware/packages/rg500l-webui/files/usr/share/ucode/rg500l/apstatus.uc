'use strict';

import { readfile } from 'fs';
import { cursor } from 'uci';

export const directory = '/tmp/rg500l/ap-status';

export function address() {
	return cursor().get('rg_ap_status', 'ap', 'address') || '';
}

export function control() {
	return cursor().get('rg_ap_status', 'ap', 'control') == '1';
}

export function uptime() {
	return int(split(readfile('/proc/uptime'), ' ')[0]);
}
