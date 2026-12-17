// The arena's conquest_units (AGENTS.md): a player is defeated only when it has no military units
// AND no finished civic centre. The stock ConquestUnits.js defeats a player at its last unit of any
// kind, so a team whose army and workers were killed lost its standing civic centre to Gaia at
// once ("lost a civic centre", by nobody) and could not train again.
{
	const cmpTrigger = Engine.QueryInterface(SYSTEM_ENTITY, IID_Trigger);
	cmpTrigger.ConquestAddVictoryCondition({
		"classFilter": "Soldier Siege Warship CivilCentre+!Foundation",
		"defeatReason": markForTranslation("%(player)s has been defeated (no military units and no civic centre).")
	});
}
