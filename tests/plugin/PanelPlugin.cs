using System;
using System.Runtime.CompilerServices;
using BepInEx;
using HarmonyLib;

// Stands in for an overhaul: code in a mod folder that only the BepInEx loader can start.
[BepInPlugin("panel.test", "PanelPlugin", "1.0.0")]
public class PanelPlugin : BaseUnityPlugin
{
    private void Awake()
    {
        Console.WriteLine("PanelPlugin started from " + Info.Location);
        // Overhauls change the game by patching its methods with Harmony.
        new Harmony("panel.test").Patch(
            AccessTools.Method(typeof(PanelPlugin), nameof(Answer)),
            postfix: new HarmonyMethod(typeof(PanelPlugin), nameof(Change)));
        Console.WriteLine("PanelPlugin patched: " + Answer());
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    public static string Answer() => "no";

    public static void Change(ref string __result) => __result = "yes";
}
