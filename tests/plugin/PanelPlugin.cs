using BepInEx;

// Stands in for an overhaul: code in a mod folder that only the BepInEx loader can start.
[BepInPlugin("panel.test", "PanelPlugin", "1.0.0")]
public class PanelPlugin : BaseUnityPlugin
{
    private void Awake() => System.Console.WriteLine("PanelPlugin started from " + Info.Location);
}
