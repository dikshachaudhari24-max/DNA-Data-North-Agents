#include <QApplication>
#include "greetingwindow.h"

int main(int argc, char *argv[]) {
    QApplication app(argc, argv);
    GreetingWindow window;
    window.show();
    return app.exec();
}
