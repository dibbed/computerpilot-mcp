using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        using (var form = new Form()) {
            form.Text=args[0];
            form.ClientSize=new Size(400,200);
            form.ShowInTaskbar=false;
            var open=new Button { Text="Open fixture modal",Name="open",Location=new Point(20,20),Width=200 };
            var status=new Label { Text="Waiting",Name="status",Location=new Point(20,70),Width=300 };
            open.Click += (sender,e) => {
                status.Text="Opened";
                form.BeginInvoke(new Action(() => {
                    using(var modal=new Form()) {
                        modal.Text=args[0]+" modal";
                        modal.ClientSize=new Size(360,180);
                        modal.ShowInTaskbar=false;
                        var confirm=new Button { Text="Confirm fixture",Name="confirm",Location=new Point(20,20),Width=180 };
                        var result=new Label { Text="Pending",Name="result",Location=new Point(20,70),Width=280 };
                        confirm.Click+=(s,ev)=>{
                            File.AppendAllText(args[1],"confirmed\n");
                            result.Text="Confirmed";
                        };
                        modal.Controls.Add(confirm);modal.Controls.Add(result);
                        modal.ShowDialog(form);
                    }
                }));
            };
            form.Controls.Add(open);form.Controls.Add(status);
            Application.Run(form);
        }
    }
}
