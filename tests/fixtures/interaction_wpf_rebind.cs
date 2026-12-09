using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 2) throw new ArgumentException("Title and event path required");
        var app = new Application();
        var window = new Window { Title=args[0], Width=400, Height=220, ShowInTaskbar=false };
        int count = File.Exists(args[1]) ? File.ReadAllLines(args[1]).Length : 0;
        var panel = new StackPanel();
        var result = new TextBlock { Text=count.ToString() };
        AutomationProperties.SetAutomationId(result, "result");
        var button = new Button { Content="Apply" };
        AutomationProperties.SetAutomationId(button, "apply");
        button.Click += (sender,e) => {
            ++count;
            File.AppendAllText(args[1], count.ToString()+"\n");
            result.Text=count.ToString();
        };
        panel.Children.Add(result);
        panel.Children.Add(button);
        window.Content=panel;
        app.Run(window);
    }
}
