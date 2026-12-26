import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const source = readFileSync(new URL('../firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/panel.js', import.meta.url), 'utf8');
const sections = new Map();
class Form {
	section(kind, name) {
		const fields = new Map();
		sections.set(name, fields);
		return { option: (type, key) => {
			const field = {
				values: [], value(v) { this.values.push(v); }, depends() {},
				formvalue() { return this.entered; }
			};
			fields.set(key, field);
			return field;
		} };
	}
	render() { return Promise.resolve({}); }
}
const view = Function('view','form','rpc','poll','_','E',source)(
	{extend: v => v}, {Map:Form}, {declare: () => async () => ({})}, {add(){}}, s=>s, ()=>({})
);
await view.render({
	'5g_evb_sim': {max_brightness:1, brightness:0, active_trigger:'none'},
	'5g_evb_air_plane': {max_brightness:255, brightness:0, active_trigger:'none'},
	'5g_evb_net_status': {max_brightness:255, brightness:255, active_trigger:'none'},
	'5g_evb_system': {max_brightness:255, brightness:255, active_trigger:'none'}
});
const sim = sections.get('sim'), a = sim.get('start'), b = sim.get('end');
assert.equal(sections.get('air_plane').get('mode').default, 'flight');
assert.ok(sections.get('air_plane').get('mode').values.includes('flight'));
assert.equal(sections.get('system').get('mode').default, 'on');
assert.equal(sections.get('system').get('mode').readonly, false);
assert.equal(sections.get('net_status').get('mode').readonly, false);
assert.equal(sim.get('mode').readonly, false);
assert.equal(sections.get('voice').get('mode').readonly, true);
a.entered='22:00';
assert.equal(b.validate('sim','06:00'), true);
assert.notEqual(b.validate('sim','22:00'), true);
for (const time of ['24:00','23:60','6:00','3;reboot'])
	assert.notEqual(a.validate('sim',time), true);
for (const field of sections.get('buttons').values()) {
	assert.equal(field.default,'none');
	assert.deepEqual(field.values,['none','wan_up','wan_down','reboot']);
}
