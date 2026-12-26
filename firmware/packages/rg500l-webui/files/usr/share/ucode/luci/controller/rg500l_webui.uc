// SPDX-License-Identifier: GPL-2.0-only
'use strict';

// The dispatcher has already authenticated the inherited admin session,
// including any configured second factor. LuCI exposes these same two
// credentials to its own client in template/header.ut.
function permission(scope, object, method) {
	// rpcd evaluates its own ACLs. The subject is always the authenticated
	// caller, including accounts without permission to call session.access.
	return ubus.call('session', 'access', {
		ubus_rpc_session: ctx.authsession, scope, object, function: method
	})?.access;
}
function live(kind) {
	http.header('Cache-Control', 'no-store');
	http.header('X-Content-Type-Options', 'nosniff');
	http.prepare_content('application/json');
	let allow = {};
	if (kind == 'radio') {
		if (!permission('ubus', 'rg500l.mobile', 'detail')) {
			http.status(403, 'Forbidden');
			return;
		}
		allow.registration = permission('ubus', 'rg500l', 'status');
		allow.context = permission('ubus', 'rg500l.mobile', 'query');
		allow.wan = allow.context && allow.registration && permission('ubus', 'network.interface.wan', 'status');
		allow.network = allow.registration && permission('ubus', 'rg500l.mobile', 'plmn');
		allow.endc = permission('ubus', 'rg500l.mobile', 'endc');
		allow.physical = true;
		allow.overview = http.formvalue('view') == 'overview';
		let sections = http.formvalue('sections');
		if (type(sections) == 'string') allow.sections = split(substr(sections,0,128), ',');
	} else {
		allow.system = permission('ubus', 'system', 'info');
		allow.resources = permission('ubus', 'rgstats', 'status');
		allow.registration = permission('ubus', 'rg500l', 'status');
		allow.link = allow.registration && permission('ubus', 'network.interface.wan', 'status');
		if (!allow.system && !allow.resources && !allow.registration) {
			http.status(403, 'Forbidden');
			return;
		}
	}
	http.write_json(require('rg500l.live').render(kind, ubus, allow));
}

return {
	live_host: function() { live('host'); },
	live_radio: function() { live('radio'); },
	session: function() {
		http.header('Cache-Control', 'no-store');
		http.header('X-Content-Type-Options', 'nosniff');
		http.prepare_content('application/json');
		const scope = http.formvalue('scope');
		if (scope != null) {
			const object = http.formvalue('object'), method = http.formvalue('permission');
			if ((scope != 'ubus' && scope != 'uci') || type(object) != 'string' || type(method) != 'string' ||
			    !match(object, /^[A-Za-z0-9_.-]{1,128}$/) || !match(method, /^[A-Za-z0-9_.-]{1,128}$/) ||
			    (scope == 'uci' && method != 'read' && method != 'write')) {
				http.status(400, 'Invalid permission query');
				return;
			}

			let allowed = permission(scope, object, method);
			if (allowed == null) {
				http.status(503, 'Session service unavailable');
				return;
			}
			http.write_json({ access: allowed == true });
			return;
		}
		http.write_json({ username: ctx.authuser, sid: ctx.authsession, token: ctx.authtoken });
	}
};
