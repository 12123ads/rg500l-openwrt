import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const source = readFileSync(new URL('../firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/usb.js', import.meta.url), 'utf8');

async function fields(usbWan) {
	const result = [];
	class Map {
		constructor(name) { this.name = name; }
		section(kind, section, type) {
			return { option: (widget, option) => {
				result.push([this.name, section, type, option]);
				return { value() {} };
			} };
		}
		render() { return Promise.resolve({}); }
	}
	const view = new Function('view', 'form', 'rpc', 'uci', 'poll', '_', 'E', source)(
		{ extend: data => data }, { Map }, { declare: () => () => ({}) },
		{ get: () => usbWan }, { add() {} }, text => text, () => ({})
	);
	await view.render([{ active: 'ecm', adb: true }]);
	return result;
}
const forwarding = { '.type': 'forwarding', src: 'usb', dest: 'wan' };
const isSharing = ([config, section, type, option]) =>
	config === 'firewall' && section === 'usb_wan' && type === 'forwarding' && option === 'enabled';
assert((await fields(forwarding)).some(isSharing));
for (const section of [null, { ...forwarding, dest: 'lan' }, { ...forwarding, '.type': 'rule' }])
	assert(!(await fields(section)).some(isSharing));
