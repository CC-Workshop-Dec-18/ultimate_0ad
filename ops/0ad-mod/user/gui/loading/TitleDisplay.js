class TitleDisplay
{
	constructor(data)
	{
		const el = Engine.GetGUIObjectByName("loadingMapName");
		if (!el)
			return;
		let map = "Arena";
		try {
			const settings = (data && data.attribs && data.attribs.settings) || {};
			map = settings.mapName || settings.Name || map;
		} catch (e) {}
		el.caption = sprintf(this.Loading, { "map": map });
	}
}

TitleDisplay.prototype.Generating = "Generating “%(map)s”";
TitleDisplay.prototype.Loading = "Loading “%(map)s”";
