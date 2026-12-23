using System;
using System.Runtime.CompilerServices;
using System.Threading;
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
        new Thread(WatchDoor) { IsBackground = true }.Start();
    }

    // Asks the game the question it asks for every player: is the server ready to let somebody in?
    private static void WatchDoor()
    {
        while (true)
        {
            Thread.Sleep(5000);
            try
            {
                var check = Activator.CreateInstance(Type.GetType("ServerStateAuthorizer, Assembly-CSharp", true));
                Console.WriteLine("PanelPlugin door: " + check.GetType().GetMethod("Authorize").Invoke(check, new object[] { null }));
            }
            catch (Exception e)
            {
                Console.WriteLine("PanelPlugin door: " + e.GetType().Name);
            }
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    public static string Answer() => "no";

    public static void Change(ref string __result) => __result = "yes";
}
