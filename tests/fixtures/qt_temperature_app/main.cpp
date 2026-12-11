#include <QApplication>
#include "temperaturewindow.h"

int main(int argc, char *argv[]) {
    QApplication app(argc, argv);
    TemperatureWindow window;
    window.show();
    return app.exec();
}
