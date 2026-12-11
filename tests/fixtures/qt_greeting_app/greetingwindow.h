#pragma once

#include <QWidget>

class QLineEdit;
class QPushButton;
class QLabel;

class GreetingWindow : public QWidget {
public:
    GreetingWindow();

private:
    QLineEdit *guestName;
    QPushButton *sayHello;
    QLabel *welcomeLabel;
};
