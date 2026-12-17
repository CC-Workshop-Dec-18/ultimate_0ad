var g_LoadingPage;

function init(data)
{
	// RL /reset often omits map title fields; never throw — jump to session.
	g_LoadingPage = { "initData": data || {} };
	try {
		Engine.SetCursor("cursor-wait");
	} catch (e) {}
}

function reallyStartGame()
{
	const data = (g_LoadingPage && g_LoadingPage.initData) ? g_LoadingPage.initData : {};
	Engine.SwitchGuiPage("page_session.xml", data);
	try {
		Engine.ResetCursor();
	} catch (e) {}
}