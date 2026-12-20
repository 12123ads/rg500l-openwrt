'use strict';
'require view';

return view.extend({
	render: function() {
		return E('div', { 'class': 'cbi-map' }, [
			E('h2', {}, ['AB256 双槽维护']),
			E('p', {}, ['当前版本未开放在线刷写。请保留已确认的备用系统。'])
		]);
	},
	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
