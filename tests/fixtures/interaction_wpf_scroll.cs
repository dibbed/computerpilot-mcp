using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Input;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 2) throw new ArgumentException("Title and event path required");
        var app = new Application();
        var window = new Window { Title = args[0], Width = 480, Height = 370, ShowInTaskbar = false };
        var stack = new StackPanel { Margin = new Thickness(15) };
        var first = new Button { Content = "First focus", Height = 35 };
        var second = new Button { Content = "Second focus", Height = 35 };
        AutomationProperties.SetAutomationId(first, "first-focus");
        AutomationProperties.SetAutomationId(second, "second-focus");
        second.GotKeyboardFocus += (sender, e) => File.AppendAllText(args[1], "focus:second\n");
        var list = new ListBox { Height = 125 };
        VirtualizingStackPanel.SetIsVirtualizing(list, false);
        for (int i=0; i<30; i++) {
            var item = new ListBoxItem { Content = "Fixture item " + i, Height = 30 };
            AutomationProperties.SetAutomationId(item, "row-" + i);
            list.Items.Add(item);
        }
        list.AddHandler(ScrollViewer.ScrollChangedEvent, new ScrollChangedEventHandler((sender,e) => {
            if (e.VerticalChange > 0) File.AppendAllText(args[1], "scroll:forward\n");
        }));
        stack.Children.Add(first); stack.Children.Add(second); stack.Children.Add(list);
        window.Content = stack;
        window.Loaded += (sender, e) => { window.Activate(); Keyboard.Focus(first); };
        app.Run(window);
    }
}
